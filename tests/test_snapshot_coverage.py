"""No-network regressions for checksum-verified full 402-cell OSM snapshot."""
import io
import json
import tempfile
import unittest
from contextlib import contextmanager
from datetime import date,datetime,timezone,timedelta
from pathlib import Path
from unittest.mock import patch

from leadhunter.core import bbox_parse
from leadhunter.osm_direct import _tiles
from leadhunter.scan_regions import PILOT_BBOXES
from leadhunter.snapshot_coverage import (
    tile_bbox, overlaps, bounds_of, snapshot_timestamp,
    matching_cells, safe_metadata, run
)
from leadhunter.tile_progress import tile_total, _load


class PbfSnapshotCoverageTests(unittest.TestCase):
    def test_all_402_cells_exactly_match_existing_public_ledger_geometry(self):
        total=0
        for region in PILOT_BBOXES:
            area=bbox_parse(region)
            count=tile_total(area)
            total+=count
            self.assertIn(count,(48,54))
            for i in range(count):
                west,south,east,north=next(_tiles(
                    area,date(2026,11,16),maximum=1,start_index=i))
                self.assertEqual(tile_bbox(area,i),(south,west,north,east))
        self.assertEqual(total,402)

    def test_no_silent_five_business_cap_or_leaked_unrelated_geometry(self):
        cell=(40.982,29.015,40.987,29.020)
        features={
          "node/"+str(i):({"id":"node/"+str(i),"name":"Test "+str(i)},
                           (40.984,29.017,40.984,29.017))
          for i in range(20)}
        features["node/99"]=({"id":"node/99","name":"far"},
                              (40.955,29.1,40.955,29.1))
        self.assertEqual(len(matching_cells(features,cell)),20)
        self.assertFalse(overlaps((40.955,29.1,40.955,29.1),cell))
        self.assertTrue(overlaps((40.982,29.015,40.982,29.015),cell))

    def test_trusted_source_timestamp_requires_recent_real_pbf_date(self):
        now=datetime(2026,11,16,12,tzinfo=timezone.utc)
        self.assertEqual(snapshot_timestamp("2026-11-15T21:00:00Z",now).year,2026)
        for wrong in ("not-dated","", "2026-11-17T00:00:00Z",
                      "2026-10-01T00:00:00Z","2026-11-15"):
            with self.subTest(wrong=wrong),self.assertRaises(RuntimeError):
                snapshot_timestamp(wrong,now)

    def test_verified_digest_and_mail_locks_required(self):
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)/"pilot.pbf"
            p.write_bytes(b'0'*4097)
            env={"GITHUB_RUN_ID":"43817606409",
                 "OSM_PILOT_FILE":str(p),"OSM_SNAPSHOT_SHA256":"a"*64,
                 "OSM_SNAPSHOT_TIMESTAMP":"2026-11-15T10:00:00Z",
                 "AUTO_MAIL_ENABLED":"false",
                 "OWNER_APPROVED_MAIL_ENABLED":"false",
                 "OWNER_NEW_LEAD_NOTICES":"false",
                 "OWNER_HOURLY_SUMMARY":"false",
                 "MAIL_PREVIEW_IN_TELEGRAM":"false"}
            with patch("leadhunter.snapshot_coverage.snapshot_timestamp",
                       return_value=datetime.now(timezone.utc)):
                self.assertEqual(safe_metadata(env)[0],"43817606409")
                for key in ("AUTO_MAIL_ENABLED","OWNER_APPROVED_MAIL_ENABLED",
                            "OWNER_NEW_LEAD_NOTICES","OWNER_HOURLY_SUMMARY",
                            "MAIL_PREVIEW_IN_TELEGRAM"):
                    copy=dict(env);copy[key]="true"
                    with self.assertRaises(RuntimeError):
                        safe_metadata(copy)
                bad=dict(env);bad["OSM_SNAPSHOT_SHA256"]="x"*64
                with self.assertRaises(RuntimeError):
                    safe_metadata(bad)

    def test_empty_crm_backfill_scans_all_cells_without_rewinding_public_cursor(self):
        class Cursor:
            def __init__(self,db): self.db=db; self.answer=None
            def __enter__(self): return self
            def __exit__(self,*args): pass
            def execute(self,sql,args=()):
                self.answer=None
                if sql.startswith("SELECT count(*),count(DISTINCT snapshot_sha256)"):
                    digests={row[0] for row in self.db.provenance.values()}
                    self.answer=(len(self.db.provenance),len(digests))
                elif sql.startswith("SELECT count(*) FROM public.owner_leads"):
                    self.answer=(len(self.db.leads),)
                elif sql.startswith("SELECT snapshot_sha256 FROM public.owner_osm_tile_snapshot_provenance"):
                    if args:
                        self.answer=((self.db.provenance[(args[0],args[1])][0],)
                                     if (args[0],args[1]) in self.db.provenance else None)
                    else:
                        self.answer=(next(iter(self.db.provenance.values()))[0],)
                elif sql.startswith("INSERT INTO public.owner_leads"):
                    lead_id=args[0]
                    if lead_id not in self.db.leads:
                        self.db.leads.add(lead_id)
                        self.answer=(lead_id,)
                elif sql.startswith("INSERT INTO public.owner_osm_tile_snapshot_provenance"):
                    region,tile,digest,source_at,candidates,added,run_id=args
                    self.db.provenance[(region,tile)]=(digest,candidates,added,run_id)
                elif sql.startswith("UPDATE public.owner_osm_tile_ledger"):
                    self.answer=(args[1],) if (args[1],args[2]) in self.db.tiles else None
                else:
                    raise AssertionError("Unexpected SQL in snapshot backfill: "+sql[:80])
            def fetchone(self): return self.answer
        class DB:
            def __init__(self):
                self.leads=set();self.provenance={};self.tiles=set()
                for i,box in enumerate(PILOT_BBOXES,1):
                    for j in range(tile_total(bbox_parse(box))):
                        self.tiles.add((f"pilot_{i}_of_8",j))
            @contextmanager
            def transaction(self): yield self
            def cursor(self): return Cursor(self)
            def close(self): pass

        with tempfile.TemporaryDirectory() as td:
            path=Path(td)/"tiles.json"
            regions={}
            for i,box in enumerate(PILOT_BBOXES,1):
                total=tile_total(bbox_parse(box))
                regions[f"pilot_{i}_of_8"]={"next":total,"total":total,
                                             "cycle":0,"stalls":0}
            path.write_text(json.dumps({"version":1,"regions":regions}))
            cursor_before=path.read_bytes()
            tile=tile_bbox(bbox_parse(PILOT_BBOXES[0]),0)
            lat=(tile[0]+tile[2])/2;lon=(tile[1]+tile[3])/2
            lead={"id":"node/3800000001","name":"Synthetic flower",
                  "category":"Çiçekçi","website":"","phone":"",
                  "address":"","email":"","score":75}
            features={lead["id"]:(lead,(lat,lon,lat,lon))}
            pbf=Path(td)/"pilot.pbf";pbf.write_bytes(b"0"*4097)
            env={"GITHUB_RUN_ID":"43817606409","OSM_PILOT_FILE":str(pbf),
                 "OSM_SNAPSHOT_SHA256":"a"*64,
                 "OSM_SNAPSHOT_TIMESTAMP":datetime.now(timezone.utc).isoformat(),
                 "AUTO_MAIL_ENABLED":"false","OWNER_APPROVED_MAIL_ENABLED":"false",
                 "OWNER_NEW_LEAD_NOTICES":"false","OWNER_HOURLY_SUMMARY":"false",
                 "MAIL_PREVIEW_IN_TELEGRAM":"false","OSM_BACKFILL_COMPLETE_CELLS":"true",
                 "TILE_PROGRESS_FILE":str(path)}
            db=DB()
            with patch("leadhunter.snapshot_coverage.parse_pilot",
                       return_value=(features,{"node":1,"way":1,"relation":0})):
                first=run(env=env,conn=db,output=lambda _:None)
                self.assertEqual(first,(402,1))
                self.assertEqual(len(db.provenance),402)
                self.assertEqual(db.leads,{lead["id"]})
                self.assertEqual(path.read_bytes(),cursor_before)
                self.assertEqual(run(env=env,conn=db,output=lambda _:None),(0,0))
                self.assertEqual(path.read_bytes(),cursor_before)

    def test_empty_crm_backfill_refuses_unproven_existing_crm(self):
        class Cursor:
            def __init__(self,leads): self.leads=leads;self.answer=None
            def __enter__(self): return self
            def __exit__(self,*args): pass
            def execute(self,sql,args=()):
                self.answer=(0,0) if "snapshot_sha256" in sql else (self.leads,)
            def fetchone(self): return self.answer
        class DB:
            def transaction(self): return self
            def __enter__(self): return self
            def __exit__(self,*args): pass
            def cursor(self): return Cursor(1)
        with self.assertRaisesRegex(RuntimeError,"CRM is not empty"):
            from leadhunter.snapshot_coverage import _assert_empty_crm_backfill_target
            _assert_empty_crm_backfill_target(DB(),"a"*64)

    def test_complete_tile_progress_after_private_durable_commit(self):
        class Cursor:
            def __init__(self,fail=False):
                self.answer=None
                self.fail=fail
            def __enter__(self): return self
            def __exit__(self,*args): pass
            def execute(self,sql,args):
                if self.fail and sql.startswith("INSERT INTO owner_leads"):
                    raise RuntimeError("synthetic private DB failure")
                self.answer = (args[0],) if sql.startswith("INSERT INTO owner_leads") else (
                    (args[1],) if sql.startswith("UPDATE owner_osm_tile_ledger") else None)
            def fetchone(self):
                return self.answer
        class DB:
            def __init__(self,fail=False):
                self.cur=Cursor(fail)
            @contextmanager
            def transaction(self):
                yield self
            def cursor(self):return self.cur
            def close(self): pass
        with tempfile.TemporaryDirectory() as td:
            path=Path(td)/"tiles.json"
            regions={}
            for i,area in enumerate(PILOT_BBOXES,1):
                total=tile_total(bbox_parse(area))
                regions[f"pilot_{i}_of_8"]={
                    "next":total-(1 if i==8 else 0),"total":total,
                    "cycle":0,"stalls":0}
            path.write_text(json.dumps({"version":1,"regions":regions}))
            lead={"id":"node/33","name":"Real-shaped synthetic flower",
                  "category":"Çiçekçi","website":"","phone":"","address":"",
                  "email":"","score":75}
            features={lead["id"]:(lead,(40.99,29.15,40.99,29.15))}
            # The last tile in area 8 might not overlap our point.
            # Supply a matching geometry for that exact final cell.
            last=tile_bbox(bbox_parse(PILOT_BBOXES[-1]),47)
            features={lead["id"]:(lead,(
                (last[0]+last[2])/2,(last[1]+last[3])/2,
                (last[0]+last[2])/2,(last[1]+last[3])/2))}
            env={"TILE_PROGRESS_FILE":str(path),"REVIEW_DATABASE_URL":"synthetic"}
            meta=("43817606409","a"*64,
                  datetime.now(timezone.utc),Path(td)/"pilot.pbf")
            with patch("leadhunter.snapshot_coverage.safe_metadata",return_value=meta),patch(
                 "leadhunter.snapshot_coverage.parse_pilot",
                 return_value=(features,{"node":1,"way":1,"relation":0})):
                with self.assertRaisesRegex(RuntimeError,"synthetic private DB"):
                    run(env=env,conn=DB(fail=True),output=lambda _:None)
                self.assertEqual(_load(path)["regions"]["pilot_8_of_8"]["next"],47)
                result=run(env=env,conn=DB(),output=lambda _:None)
                self.assertEqual(result,(1,1))
                self.assertEqual(_load(path)["regions"]["pilot_8_of_8"]["next"],48)
                self.assertEqual(run(env=env,conn=DB(),output=lambda _:None),(0,0))


if __name__=="__main__":
    unittest.main()
