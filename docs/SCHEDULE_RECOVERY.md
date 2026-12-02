# Saatlik zamanlayıcı kurtarma

GitHub Actions zamanlanmış olayları gecikebilir veya hiç başlamayabilir. `render.yaml`
yalnızca inceleme için hazırlanmıştır; Render'da servis oluşturulmadıkça çalışmaz.

Render cron, UTC her saatin 45. dakikasında önce aynı saat içinde GitHub'da
`lead-digest.yml` ve `gmail-delivery-watch.yml` çalışması olup olmadığını okur.
Yoksa yalnızca eksik iş akışını `main` üzerinden tetikler. GitHub API hatasında
hiçbir işi tetiklemeden başarısız olur. Tarama için `outreach_enabled=false`
gönderir; bu seçeneğin iş akışında gerçek SMTP'yi kapattığı kodla doğrulanmadan
Render servisi etkinleştirilmemelidir.

GitHub'ın gecikmiş planlı olayı bu kontrolden sonra da başlayabileceği için,
tarama iş akışı önce özel Neon'da aynı UTC saat için atomik ve kalıcı bir claim
almalıdır. Claim yoksa veya veritabanı erişilemiyorsa tarama başlamamalıdır.
Bu koşul ve şema migrasyonu canlı ortamda doğrulanmadan servis etkinleştirilmez.

Render secret `GITHUB_ACTIONS_DISPATCH_TOKEN`, yalnızca
`emirhankaya985-cloud/musteri-avcisi-ai` deposu için Actions yazma iznine sahip
olmalıdır. Değeri depoya, loga veya sohbete yazılmamalıdır. Render cron ücretli
olabilir. Etkinleştirmeden önce maliyet ve iki iş akışının çakışma davranışı
kontrol edilmelidir.
