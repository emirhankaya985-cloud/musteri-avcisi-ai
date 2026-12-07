"""Bounded direct outreach explicitly requested by the owner on 2026-10-29.

All recipient addresses, frozen content and delivery state remain private.
SMTP acceptance is not evidence of inbox delivery. Never retry uncertain mail.
"""
import hashlib
import html
import json
from datetime import datetime
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo
from functools import wraps
from .outreach import draft_mail, send_mail, valid_recipient, mail_history_blocked
from .gmail_selftest import sender_credentials


def daily_mail_limit(env):
    """Zero means no per-day count cap; other stops remain fail-closed."""
    raw = str(env.get('AUTO_MAIL_DAILY_LIMIT', '0')).strip()
    if not raw.isdigit():
        raise RuntimeError('Automatic daily mail quota must be a non-negative integer')
    value = int(raw)
    return None if value == 0 else value


def _same_official_host(website, source_url):
    def host(value):
        value = str(value or '').strip()
        if '://' not in value:
            value = 'https://' + value
        try:
            parsed = urlsplit(value)
            if (parsed.scheme != 'https' or not parsed.hostname
                    or parsed.username or parsed.password
                    or parsed.port not in (None, 443)):
                return None
            return parsed.hostname.casefold().removeprefix('www.')
        except ValueError:
            return None
    site_host = host(website)
    source_host = host(source_url)
    return bool(site_host and source_host and site_host == source_host)


def check_config(env):
    if mail_history_blocked(env):
        raise RuntimeError('Business mail paused: prior history not reconciled')
    if env.get('AUTO_MAIL_ENABLED') != 'true':
        raise RuntimeError('Automatic mail is disabled')
    if not env.get('REVIEW_DATABASE_URL'):
        raise RuntimeError('Automatic mail requires private storage')
    sender_credentials(env)
    daily_mail_limit(env)
    mode = env.get('MAIL_DRAFT_MODE', 'template')
    if mode not in ('template', 'ai'):
        raise RuntimeError('Invalid mail draft mode')
    if mode == 'ai':
        if not all(env.get(k) for k in ('MAIL_AI_API_KEY','MAIL_AI_MODEL','MAIL_AI_URL')):
            raise RuntimeError('AI mail configuration missing; no business email sent')
        if not env['MAIL_AI_URL'].startswith('https://'):
            raise RuntimeError('AI mail endpoint must use HTTPS')


def template_mail(lead):
    from .proposal_review import build_proposal_review
    name = ' '.join(str(lead.get('name') or 'İşletmeniz').split())[:100]
    review = build_proposal_review(lead)
    service = review.get('service')
    if service:
        subject = f'{name} için {service.lower()} hakkında kısa öneri'
    else:
        subject = f'{name} için kısa bir araştırma sorusu'
    proposal = review['draft']
    return {'subject':subject,'body':
            f'Merhaba {name} ekibi,\n\n'
            'Ben Emirhan Kaya. Faultline Studio adıyla web geliştirme ve iş süreçlerini '
            'kolaylaştıran yazılım çözümleri üzerine çalışıyorum.\n\n'
            + proposal + '\n\n'
            'İlginizi çekerse size özel kısa bir örnek hazırlayıp paylaşabilirim. '
            'Böyle bir çalışmayı değerlendirmek ister misiniz?\n\n'
            'Bu konuda tekrar iletişim kurulmasını istemiyorsanız yanıtınızda '
            'belirtmeniz yeterli.\n\n'
            'İyi çalışmalar,\nEmirhan Kaya\nFaultline Studio'}


def compose_mail(lead, env, opener):
    if env.get('MAIL_DRAFT_MODE', 'template') == 'ai':
        return draft_mail(lead, env, opener)
    return template_mail(lead)


def report_text(lead, record):
    esc = lambda value: html.escape(str(value))
    state = record['state']
    label = {'accepted':'✅ Gmail SMTP kabul etti; gelen kutusu teslimi doğrulanmadı.',
             'sending':'⚠️ Sonuç belirsiz; otomatik tekrar kapalı. Gönderilenler kontrol edilmeli.',
             'uncertain':'⚠️ Sonuç belirsiz; otomatik tekrar kapalı. Gönderilenler kontrol edilmeli.',
             'skipped':'⏭️ Mail atlanmış: geçerli e-posta adresi bulunamadı.',
             'duplicate':'⏭️ Aynı alıcı daha önce işlendi; tekrar mail atılmadı.'}[state]
    lines = ['<b>Müşteri Avcısı AI — Mail sonucu</b>',
             '🏪 '+esc(lead.get('name','İşletme')),label]
    if record.get('recipient'):
        lines.append('Alıcı: '+esc(record['recipient']))
    if record.get('subject'):
        lines.extend(['Konu: '+esc(record['subject']), '\n'+esc(record['body'])])
    return '\n'.join(lines)


def private_operation(method):
    @wraps(method)
    def wrapped(*args, **kwargs):
        try:
            return method(*args, **kwargs)
        except Exception:
            raise RuntimeError('Private automatic mail operation failed; details redacted') from None
    return wrapped


class AutoMailStore:
    def __init__(self, review):
        self.db = review.db

    @private_operation
    def load(self, lead_id):
        with self.db.cursor() as cur:
            cur.execute('SELECT lead_data,status FROM owner_leads WHERE osm_id=%s',(lead_id,))
            row = cur.fetchone()
        if not row:
            return None
        data = json.loads(row[0]) if isinstance(row[0],str) else row[0]
        return data, row[1]

    @private_operation
    def actionable(self, lead_id):
        existing = self.load(lead_id)
        if not existing:
            return True
        data,status = existing
        if status != 'review':
            return False
        return (data.get('_auto_mail', {}).get('state', 'draft') == 'draft'
                and data.get('_mail', {}).get('state') not in ('sending','accepted'))

    @private_operation
    def reputation_paused(self):
        """Sender-level stop based on immutable acceptance + observed bounces."""
        with self.db.cursor() as cur:
            cur.execute(
                "SELECT COUNT(*) FILTER (WHERE lead_data->'_auto_mail'->>'state'='accepted'"
                " OR lead_data->'_mail'->>'state'='accepted'),"
                " COUNT(*) FILTER (WHERE lead_data->'_auto_mail'->'delivery_feedback'->>'state'='failed'"
                " OR lead_data->'_mail'->'delivery_feedback'->>'state'='failed')"
                " FROM owner_leads")
            accepted, failed = cur.fetchone()
        return int(accepted or 0) >= 10 and int(failed or 0) * 100 >= int(accepted) * 15

    @private_operation
    def prepare(self, lead, env, opener):
        # Private registration is immutable once a mail record exists.
        with self.db.cursor() as cur:
            cur.execute("INSERT INTO owner_leads (osm_id,lead_data,status) VALUES (%s,%s::jsonb,'review') "
                        'ON CONFLICT (osm_id) DO NOTHING RETURNING (xmax = 0)',
                        (lead['id'],json.dumps(lead)))
            inserted = cur.fetchone()
        if inserted and inserted[0] is True:
            with self.db.cursor() as cur:
                cur.execute("SELECT to_regclass('owner_lead_lifecycle_state')")
                lifecycle_ready = cur.fetchone()[0] is not None
            if lifecycle_ready:
                from .lifecycle_store import record_transition
                eligibility = lead.get('marketing_eligibility')
                opted_out = (isinstance(eligibility, dict)
                             and eligibility.get('opted_out') is True)
                initial_stage = 'do_not_contact' if opted_out else 'new_discovered'
                record_transition(
                    self.db, lead['id'], initial_stage,
                    idempotency_key=f"discover:{lead['id']}",
                    reason=("New OSM business registered with existing opt-out suppression"
                            if opted_out else
                            "New OSM business registered for automatic contact review"),
                    evidence_refs=(f"osm://{lead['id']}",),
                )
        data,status = self.load(lead['id'])
        if status in ('rejected','deferred','email_sent'):
            return None
        previous_record = data.get('_auto_mail') or {}
        if previous_record:
            # A source-backed public address found later may replace a prior
            # no-address/MX skip with a fresh unsent draft. Never revive a
            # previously claimed, uncertain, accepted, or opted-out lead.
            source = str(lead.get('email_source') or data.get('email_source') or '')
            has_research_address = (
                previous_record.get('state') == 'skipped'
                and _same_official_host(lead.get('website') or data.get('website'), source)
                and valid_recipient(lead.get('email') or data.get('email'))
                and not (data.get('marketing_eligibility') or {}).get('opted_out')
                and (data.get('_mail') or {}).get('state') not in
                    ('sending','accepted','uncertain')
            )
            if not has_research_address:
                return previous_record
        from .contact_email import discover_email
        from .mail_tracking import assess_contact
        # Tier-3 qualification is private research only; never copy it into
        # public OSM state or infer it from an OSM website tag.
        qualification = data.get('qualification')
        if isinstance(qualification, dict):
            lead = {**lead, 'qualification': qualification}
        lead = assess_contact(lead, discover=discover_email)
        recipient = str(lead.get('email') or '').strip().lower()
        if valid_recipient(recipient) and lead['email_check'] == 'mx_present':
            record = compose_mail(lead,env,opener)
            record.update(recipient=recipient,state='draft',
                          recipient_source=lead.get('email_source') or 'OSM business contact tag',
                          email_check=lead['email_check'])
        else:
            record = {'state':'skipped', 'email_check':lead['email_check']}
        record['id'] = hashlib.sha256(('automatic:'+lead['id']).encode()).hexdigest()[:24]
        with self.db.cursor() as cur:
            cur.execute("UPDATE owner_leads SET lead_data=jsonb_set(lead_data,'{_auto_mail}',%s::jsonb),"
                        "updated_at=now() WHERE osm_id=%s AND status='review' "
                        "AND (NOT (lead_data ? '_auto_mail') OR "
                        "lead_data#>>'{_auto_mail,state}'='skipped') "
                        "AND coalesce(lead_data#>>'{_mail,state}','') NOT IN "
                        "('sending','accepted','uncertain') "
                        "AND coalesce(lead_data->'marketing_eligibility'->>'opted_out','false') <> 'true'",
                        (json.dumps(record),lead['id']))
        data,status = self.load(lead['id'])
        return data.get('_auto_mail')

    @private_operation
    def claim(self, lead_id, env=None):
        # Serialize recipient, daily quota and reputation checks on the SAME
        # committed PostgreSQL transaction; no public-file counters or resets.
        env = {} if env is None else env
        cap = daily_mail_limit(env)
        local_day = datetime.now(ZoneInfo('Europe/Istanbul')).date().isoformat()
        with self.db.transaction():
            with self.db.cursor() as cur:
                cur.execute('SELECT pg_advisory_xact_lock(789654321)')
                cur.execute('SELECT lead_data,status FROM owner_leads WHERE osm_id=%s FOR UPDATE',(lead_id,))
                row = cur.fetchone()
                if not row:
                    return None
                data = json.loads(row[0]) if isinstance(row[0],str) else row[0]
                record = data.get('_auto_mail') or {}
                if row[1] != 'review' or record.get('state') != 'draft':
                    return None
                recipient = record['recipient']
                from .mail_tracking import normalized_email
                sender = normalized_email(env.get('GMAIL_SENDER_ADDRESS'))
                if sender and normalized_email(recipient) == sender:
                    # Scheduled business outreach must never become a sender
                    # self-test, even if that address appears in CRM.
                    return None
                # The scheduled automation is never allowed to infer legal
                # marketing eligibility from an OSM address or an MX record.
                # Business/IYS status, consent evidence and freshness are private.
                if env.get('AUTO_MAIL_ENABLED') == 'true':
                    from .recipient_eligibility import eligible_recipient
                    if not eligible_recipient(data, recipient, env=env):
                        return None
                cur.execute("SELECT osm_id FROM owner_leads WHERE osm_id<>%s AND ("
                            "(lower(btrim(lead_data->'_auto_mail'->>'recipient'))=%s AND "
                            "lead_data->'_auto_mail'->>'state' IN ('sending','accepted','uncertain')) OR "
                            "(lower(btrim(lead_data->'_mail'->>'recipient'))=%s AND "
                            "lead_data->'_mail'->>'state' IN ('sending','accepted','uncertain')) OR "
                            "((status IN ('rejected','deferred') OR "
                            "lead_data->'marketing_eligibility'->>'opted_out'='true') AND "
                            "(lower(btrim(lead_data->'_auto_mail'->>'recipient'))=%s OR "
                            "lower(btrim(lead_data->'_mail'->>'recipient'))=%s OR "
                            "lower(btrim(lead_data->>'email'))=%s)) OR "
                            "(lead_data#>>'{_auto_mail,delivery_feedback,reason}' "
                            "IN ('dns_nxdomain','relay_denied') AND "
                            "lower(split_part(lead_data#>>'{_auto_mail,recipient}','@',2))=%s)"
                            ") LIMIT 1",
                            (lead_id,recipient,recipient,recipient,recipient,recipient,
                             recipient.rsplit('@',1)[-1]))
                duplicate = bool(cur.fetchone())
                if not duplicate:
                    # Old records may use a different recipient and OSM ID for
                    # the same real business. Hold a single advisory lock across
                    # the comparison and update, including parallel runners.
                    from .mail_tracking import already_contacted
                    cur.execute(
                        "SELECT lead_data FROM owner_leads WHERE osm_id<>%s AND ("
                        "lead_data->'_auto_mail'->>'state' IN ('sending','accepted','uncertain') OR "
                        "lead_data->'_mail'->>'state' IN ('sending','accepted','uncertain'))",
                        (lead_id,))
                    duplicate = any(already_contacted(data, prior if isinstance(prior, dict)
                        else json.loads(prior)) for (prior,) in cur.fetchall())
                if duplicate:
                    record['state'] = 'duplicate'
                else:
                    # Existing SMTP acceptances are not proof of delivery.
                    # 3 failed notices among 15 prior acceptances currently
                    # trigger this automatic fail-closed reputation circuit.
                    cur.execute(
                        "SELECT count(*) FILTER (WHERE "
                        "lead_data->'_auto_mail'->>'state'='accepted' OR "
                        "lead_data->'_mail'->>'state'='accepted'),"
                        "count(*) FILTER (WHERE "
                        "lead_data->'_auto_mail'->'delivery_feedback'->>'state'='failed' OR "
                        "lead_data->'_mail'->'delivery_feedback'->>'state'='failed'),"
                        "count(*) FILTER (WHERE ("
                        "lead_data->'_auto_mail'->>'claimed_day'=%s AND "
                        "lead_data->'_auto_mail'->>'state' IN ('sending','accepted','uncertain')) OR ("
                        "lead_data->'_mail'->>'claimed_day'=%s AND "
                        "lead_data->'_mail'->>'state' IN ('sending','accepted','uncertain'))) "
                        "FROM owner_leads", (local_day, local_day))
                    accepted, failed, used = cur.fetchone()
                    if int(accepted or 0) >= 10 and int(failed or 0) * 100 >= int(accepted) * 15:
                        # Keep draft eligible for later after genuine remediation;
                        # never consume a daily slot or fabricate a mail claim.
                        return None
                    if cap is not None and int(used or 0) >= cap:
                        return None
                    record['state'] = 'sending'
                    if env.get('AUTO_MAIL_ENABLED') == 'true' and env.get('MAIL_FRESH_CONSENT_SINCE'):
                        record['fresh_consent_verified'] = True
                    record['claimed_day'] = local_day
                cur.execute("UPDATE owner_leads SET lead_data=jsonb_set(lead_data,'{_auto_mail}',%s::jsonb),"
                            'updated_at=now() WHERE osm_id=%s',(json.dumps(record),lead_id))
        # Caller may use SMTP only AFTER the claim transaction commits.
        return record if record['state']=='sending' else None

    @private_operation
    def finish(self, lead_id, state):
        with self.db.transaction():
            with self.db.cursor() as cur:
                cur.execute("UPDATE owner_leads SET lead_data=jsonb_set(lead_data,'{_auto_mail,state}',%s::jsonb), "
                            "status=CASE WHEN %s='accepted' THEN 'email_sent' ELSE status END,updated_at=now() "
                            "WHERE osm_id=%s AND lead_data->'_auto_mail'->>'state'='sending' "
                            "RETURNING lead_data->'_auto_mail'->>'id'",
                            (json.dumps(state),state,lead_id))
                row = cur.fetchone()
            if state == 'accepted' and row and row[0]:
                from .mail_lifecycle import record_smtp_acceptance
                record_smtp_acceptance(self.db, lead_id, claim_id=row[0])

    @private_operation
    def pending_reports(self):
        with self.db.cursor() as cur:
            cur.execute("SELECT osm_id,lead_data FROM owner_leads WHERE "
                        "lead_data->'_auto_mail'->>'state' IN ('accepted','uncertain','sending','skipped','duplicate') "
                        "AND NOT (lead_data->'_auto_mail' ? 'telegram_reported') ORDER BY updated_at LIMIT 5")
            rows = cur.fetchall()
        return [(lid,json.loads(data) if isinstance(data,str) else data) for lid,data in rows]

    @private_operation
    def reported(self, lead_id, message_id):
        with self.db.cursor() as cur:
            cur.execute("UPDATE owner_leads SET lead_data=jsonb_set(lead_data,'{_auto_mail,telegram_reported}',%s::jsonb) "
                        'WHERE osm_id=%s',(json.dumps(message_id),lead_id))


def deliver(lead, store, env, opener, mail_sender=send_mail):
    # This function is the last pre-SMTP boundary, not just an orchestration
    # helper. Never prepare, claim or send when the global safety switch is off,
    # even if a different caller accidentally invokes deliver directly.
    if env.get('AUTO_MAIL_ENABLED') != 'true' or mail_history_blocked(env):
        return 'paused'
    record = store.prepare(lead,env,opener)
    if not record or record['state'] != 'draft':
        return 'not_actionable'
    record = store.claim(lead['id'], env)
    if not record:
        return 'paused'
    try:
        mail_sender(record,{**env,'OWNER_APPROVED_MAIL_ENABLED':'true'})
    except RuntimeError:
        store.finish(lead['id'],'uncertain')
        return 'attempted'
    store.finish(lead['id'],'accepted')
    return 'attempted'


def flush_reports(store, env, opener):
    count = 0
    for lead_id,lead in store.pending_reports():
        text = report_text(lead,lead['_auto_mail'])
        # Split after HTML escaping so even long names/text preserve full content.
        # HTML messages are sent in short plain-text-compatible chunks below.
        import html as html_module
        plain = html_module.unescape(text.replace('<b>','').replace('</b>',''))
        from .telegram_buttons import api
        last_id = None
        for start in range(0,len(plain),3000):
            result = api(env['TELEGRAM_BOT_TOKEN'],'sendMessage',{
                'chat_id':env['TELEGRAM_CHAT_ID'],'text':plain[start:start+3000],
                'disable_web_page_preview':True},opener)
            if not isinstance(result,dict) or type(result.get('message_id')) is not int:
                raise RuntimeError('Automatic mail report delivery not confirmed')
            last_id = result['message_id']
        store.reported(lead_id,last_id)
        count += 1
    return count
