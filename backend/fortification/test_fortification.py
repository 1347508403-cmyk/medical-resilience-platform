from __future__ import annotations
from contextlib import closing
from http.server import ThreadingHTTPServer
import importlib.util
import json
from pathlib import Path
import shutil
import sqlite3
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from .agent import run_agent
from .matcher import DEFAULT_DB, catalog, connect, match_parameters, save_run, site_factor

EXAMPLES=Path(__file__).resolve().parent/"examples"


def example(name="changping_building"):
    return json.loads((EXAMPLES/(name+".json")).read_text(encoding="utf-8"))


class MatchingTests(unittest.TestCase):
    def test_changping_building_rare_and_field_sources(self):
        r=match_parameters(example())
        self.assertEqual(r["status"],"matched")
        self.assertEqual(r["parameters"]["basic_pga_ii_g"],.2)
        self.assertEqual(r["parameters"]["building_design_group"],2)
        self.assertEqual(r["parameters"]["site_basic_tg_s"],.55)
        self.assertEqual(r["parameters"]["target_tg_s"],.60)
        self.assertEqual(r["parameters"]["alpha_max"],.9)
        ids={s["id"] for s in r["sources"]}
        self.assertTrue(all(set(v)<=ids for v in r["field_sources"].values()))
        self.assertEqual(next(s for s in r["sources"] if s["id"]=="group_from_ii_tg")["source_kind"],"commentary")

    def test_town_value_cannot_fall_back_to_county_center(self):
        req=example("qingshui_regional")
        r=match_parameters(req)
        self.assertEqual(r["parameters"]["basic_pga_ii_g"],.10)
        self.assertEqual(r["parameters"]["building_group_reference"],3)
        self.assertIsNone(r["parameters"]["building_design_group"])
        self.assertEqual(r["parameters"]["site_basic_pga_g"],.125)
        self.assertEqual(r["parameters"]["regional_intensity"],7)
        self.assertEqual(r["parameters"]["site_basic_tg_s"],.65)
        req.update(profile="building_2016")
        req["location"].update(town="未收录镇")
        self.assertEqual(match_parameters(req)["status"],"not_in_active_library")
        req["location"].pop("town");req["location"]["scope"]="county_center"
        center=match_parameters(req)["parameters"]
        self.assertEqual((center["basic_pga_ii_g"],center["building_design_group"]),(.2,2))

    def test_015_and_030_are_not_collapsed(self):
        req=example("qingshui_regional");req["location"]["town"]="斋堂镇"
        r=match_parameters(req)["parameters"]
        self.assertEqual((r["basic_pga_ii_g"],r["regional_intensity"]),(.15,7))
        req["location"].update(county="平谷区",town="马坊(地区)镇")
        r=match_parameters(req)["parameters"]
        self.assertEqual((r["basic_pga_ii_g"],r["regional_intensity"]),(.3,8))

    def test_missing_site_keeps_baseline_and_does_not_assume_ii(self):
        req=example();req.pop("site")
        r=match_parameters(req)
        self.assertEqual(r["status"],"matched_baseline")
        self.assertIsNone(r["parameters"]["site_class"])
        self.assertFalse(r["ready_for_spectrum"])
        self.assertEqual(r["parameters"]["basic_tg_ii_s"],.4)

    def test_scope_and_coordinates(self):
        req=example();req["scope_confirmed"]=False
        self.assertEqual(match_parameters(req)["status"],"needs_scope_confirmation")
        req["scope_confirmed"]=True
        req["location"]={"longitude":116.2,"latitude":40.2,"crs":"EPSG:4326","scope":"project_site"}
        r=match_parameters(req)
        self.assertEqual(r["status"],"needs_spatial_data")
        self.assertIsNone(r["parameters"])
        req["location"].pop("crs")
        with self.assertRaisesRegex(ValueError,"crs"): match_parameters(req)

    def test_national_enabled_without_historical_substitution(self):
        req=example();req["location"].update(province="河北省",county="正定县",town="正定镇")
        self.assertEqual(match_parameters(req)["status"],"matched")
        req=example();req["location"].update(county="密云区",town="密云镇")
        self.assertEqual(match_parameters(req)["status"],"not_in_active_library")
        req["location"]["county"]="密云县"
        self.assertEqual(match_parameters(req)["status"],"matched")

    def test_reviewed_alias_and_ambiguous_names(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"test.sqlite3";shutil.copy2(DEFAULT_DB,path)
            with closing(sqlite3.connect(path)) as db, db:
                ident=db.execute("SELECT id FROM location_parameter WHERE county='密云县' AND town='密云镇'").fetchone()[0]
                db.execute("INSERT INTO place_alias VALUES(NULL,?,?,?,?,?,?,?)",
                    (ident,"北京市","","密云区","密云镇","测试映射证据","test"))
                src=db.execute("SELECT * FROM location_parameter WHERE id=?",(ident,)).fetchone()
                other=list(src);other[0]="test-other";other[5]="另一地级市"
                db.execute("INSERT INTO location_parameter VALUES("+",".join("?" for _ in other)+")",other)
            req=example();req["location"].update(county="密云区",town="密云镇")
            r=match_parameters(req,path)
            self.assertEqual(r["matched_location"]["id"],ident)
            self.assertEqual(r["aliases_used"][0]["evidence"],"测试映射证据")
            req["location"]["county"]="密云县"
            self.assertEqual(match_parameters(req,path)["status"],"ambiguous_location")

    def test_fa_interpolation_and_opt_in(self):
        with connect() as db:
            rule=json.loads(db.execute("SELECT payload_json FROM rule WHERE id='site_fa'").fetchone()[0])
        self.assertAlmostEqual(site_factor(.075,"III",rule),1.275)
        self.assertEqual(site_factor(.01,"I0",rule),.72)
        self.assertEqual(site_factor(.8,"IV",rule),.9)
        req=example("qingshui_regional");req.pop("apply_appendix_e")
        r=match_parameters(req)
        self.assertEqual(r["status"],"matched_baseline")
        self.assertIsNone(r["parameters"]["site_basic_pga_g"])

    def test_hazard_ranges_and_two_rare_tg_rules(self):
        req=example("qingshui_regional");req["hazard_level"]="rare"
        r=match_parameters(req)
        self.assertEqual(r["hazard_pga_constraint_ii"]["pga_ii_range_g"],[.16,.23])
        self.assertIsNone(r["parameters"]["target_tg_s"])
        req["rare_tg_increment_s"]=.07
        r=match_parameters(req)
        self.assertEqual(r["parameters"]["target_tg_s"],.72)
        self.assertFalse(r["ready_for_spectrum"])
        self.assertTrue(any("PGA选值" in item for item in r["missing_fields"]))
        req["hazard_level"]="frequent";req.pop("rare_tg_increment_s")
        r=match_parameters(req)
        self.assertAlmostEqual(r["hazard_pga_constraint_ii"]["pga_ii_lower_bound_g"],.1/3,places=7)
        req=example();req["rare_tg_increment_s"]=.07
        with self.assertRaises(ValueError): match_parameters(req)

    def test_site_depth_and_velocity_boundary_cases(self):
        cases=[(0,801,"I0"),(0,800,"I1"),(0,501,"I1"),
               (4.99,500,"I1"),(5,500,"II"),(3,250,"II"),(50,250,"III"),
               (2.99,150,"I1"),(3,150,"II"),(15,150,"III"),(80,150,"IV")]
        for depth,speed,expected in cases:
            with self.subTest(depth=depth,speed=speed):
                req=example();req["site"]={"cover_depth_m":depth,"allow_appendix_d":True,"evidence":"测试勘察依据",
                    "rock_vs_m_s" if depth==0 else "equivalent_vs_m_s":speed}
                self.assertEqual(match_parameters(req)["parameters"]["site_class"],expected)
        req["site"]["equivalent_vs_m_s"]=501
        with self.assertRaisesRegex(ValueError,"给定单元"): match_parameters(req)

    def test_equivalent_velocity_uses_harmonic_mean_and_clipped_depth(self):
        req=example();req["site"]={"cover_depth_m":30,"allow_appendix_d":True,"evidence":"测试层表",
            "layers":[{"thickness_m":10,"vs_m_s":200},{"thickness_m":30,"vs_m_s":400}]}
        r=match_parameters(req)
        self.assertAlmostEqual(r["site_resolution"]["equivalent_vs_m_s"],20/(10/200+10/400),places=6)
        self.assertEqual(r["parameters"]["site_class"],"II")
        req["site"]["layers"].pop()
        with self.assertRaisesRegex(ValueError,"未覆盖"): match_parameters(req)

    def test_input_validation(self):
        for mutate in [lambda r:r.update(scope_confirmed="true"),lambda r:r.update(foo=1),
                       lambda r:r["site"].update({"class":"I"}),
                       lambda r:r["site"].update({"cover_depth_m":float("nan")}),
                       lambda r:r["site"].update({"allow_appendix_d":"yes"})]:
            req=example();mutate(req)
            with self.assertRaises(ValueError): match_parameters(req)
        req=example();req["site"].pop("evidence")
        self.assertEqual(match_parameters(req)["status"],"matched_baseline")

    def test_database_counts_and_audit(self):
        meta=catalog()
        self.assertEqual(sum(row["count"] for row in meta["coverage"]),40535)
        self.assertEqual(meta["national_raw_rows"],40488)
        self.assertEqual(meta["national_extracted_rows_pending_review"],2)
        self.assertEqual(meta["spatial_zones"],0)
        with connect() as db:
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0],"ok")
            self.assertFalse(db.execute("PRAGMA foreign_key_check").fetchall())
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"audit.sqlite3";shutil.copy2(DEFAULT_DB,path)
            req=example();r=match_parameters(req,path);ident=save_run(req,r,path)
            with closing(sqlite3.connect(path)) as db:
                stored=json.loads(db.execute("SELECT result_json FROM match_run WHERE id=?",(ident,)).fetchone()[0])
                self.assertEqual(stored,r)

    def test_agent_confirm_missing_profile_and_conflicts(self):
        payload=example("agent_request");payload.pop("confirm_extracted_location")
        self.assertEqual(run_agent(payload)["status"],"needs_location_confirmation")
        payload["confirm_extracted_location"]=True
        self.assertTrue(run_agent(payload)["tool_called"])
        payload["context"].pop("profile")
        self.assertEqual(run_agent(payload)["status"],"needs_profile")
        payload=example("agent_request");payload["message"]+="还是门头沟区清水镇？"
        self.assertEqual(run_agent(payload)["status"],"needs_clarification")


class HTTPTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if importlib.util.find_spec("backend.server") is None:
            raise unittest.SkipTest("独立交付包不包含原平台服务；HTTP集成测试在原项目中执行")
        from backend.server import Handler
        class QuietHandler(Handler):
            def log_message(self,*args): pass
        cls.server=ThreadingHTTPServer(("127.0.0.1",0),QuietHandler)
        cls.thread=threading.Thread(target=cls.server.serve_forever,daemon=True);cls.thread.start()
        cls.base=f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown();cls.server.server_close();cls.thread.join(timeout=3)

    def query(self,path,payload=None):
        req=Request(self.base+path,data=json.dumps(payload).encode() if payload is not None else None,
                    headers={"Content-Type":"application/json"})
        with urlopen(req,timeout=10) as response:
            return response.status,json.load(response)

    def test_catalog_match_agent_and_existing_health(self):
        self.assertEqual(self.query("/api/fortification/catalog")[1]["spatial_zones"],0)
        self.assertEqual(self.query("/api/fortification/match",example())[1]["status"],"matched")
        self.assertTrue(self.query("/api/fortification/agent",example("agent_request"))[1]["tool_called"])
        self.assertIn("正定镇",self.query("/api/fortification/locations",{"province":"河北省","county":"正定县","field":"town"})[1]["values"])
        self.assertEqual(self.query("/api/fortification/sources",{"document_id":"gb50011","province":"四川省","query":"汶川县"})[1]["status"],"source_results")
        self.assertEqual(self.query("/api/health")[1]["systems"],["medical","road"])
        with self.assertRaises(HTTPError) as error: self.query("/api/fortification/match",{"profile":"invalid"})
        self.assertEqual(error.exception.code,400)


if __name__=="__main__":
    unittest.main()
