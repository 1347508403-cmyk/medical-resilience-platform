from __future__ import annotations
from contextlib import closing
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request,urlopen
from .agent import run_agent
from .matcher import DEFAULT_DB,catalog,connect,match_parameters,save_run
from .knowledge import list_locations,search_sources
from .web import Handler


def request(province,prefecture,county,town='',scope='township_seat',profile='regional_2015'):
    return {'profile':profile,'location':{'province':province,'prefecture':prefecture,'county':county,'town':town,'scope':scope},'scope_confirmed':True}


class NationalTests(unittest.TestCase):
    def test_every_province_and_special_scopes(self):
        with connect() as db:
            rows=db.execute("SELECT * FROM location_parameter WHERE document_id='gb18306' GROUP BY province ORDER BY province").fetchall()
        self.assertEqual(len(rows),31)
        for row in rows:
            with self.subTest(province=row['province']):
                req=request(row['province'],row['prefecture'],row['county'],row['town'],row['applicability'])
                res=match_parameters(req)
                self.assertEqual(res['status'],'matched_baseline')
                self.assertEqual(res['parameters']['basic_pga_ii_g'],row['pga_ii_g'])
        for province,county,pga in [('海南省','三沙市',.10),('新疆维吾尔自治区','北屯市',.10),('新疆维吾尔自治区','铁门关市',.20)]:
            res=match_parameters(request(province,'',county,scope='city_seat'))
            self.assertEqual(res['parameters']['basic_pga_ii_g'],pga)
        with connect() as db:
            row=db.execute("SELECT * FROM location_parameter WHERE prefecture='大兴安岭地区' AND county='' LIMIT 1").fetchone()
        res=match_parameters(request(row['province'],row['prefecture'],'',row['town']))
        self.assertEqual(res['status'],'matched_baseline')

    def test_exceptions_are_quarantined_and_duplicates_preserved(self):
        for province,pref,county,town,value,page in [('黑龙江省','牡丹江市','林口县','刁翎镇',.3,63),('广东省','广州市','越秀区','东山街道',.1,147)]:
            result=match_parameters(request(province,pref,county,town))
            self.assertEqual(result['status'],'needs_source_review')
            self.assertIsNone(result['parameters'])
            self.assertEqual(result['exceptions'][0]['tg_ii_s'],value)
            self.assertEqual(result['exceptions'][0]['pdf_page'],page)
            self.assertIn(str(page),result['exceptions'][0]['check_note'])
        r=match_parameters(request('陕西省','西安市','户县','甘河镇'))
        self.assertEqual(r['status'],'matched_baseline')
        self.assertEqual(len(r['source_occurrences']),2)
        self.assertEqual(r['parameters']['basic_pga_ii_g'],.20)
        self.assertEqual(catalog()['source_count_differences'],12)

    def test_hong_kong_macao_taiwan_and_different_source_scopes(self):
        for province,county,pga,group in [('香港特别行政区','香港',.15,2),('澳门特别行政区','澳门',.10,2),('台湾省','台北市',.30,3),('台湾省','嘉义县',.40,3),('台湾省','妈祖县',.05,3)]:
            r=match_parameters(request(province,'',county,scope='county_center',profile='building_2016'))
            self.assertEqual((r['parameters']['basic_pga_ii_g'],r['parameters']['building_design_group']),(pga,group))
            self.assertEqual(r['sources'][0]['pdf_page'],234)
        a=match_parameters(request('新疆维吾尔自治区','','北屯市',scope='county_center',profile='building_2016'))
        c=match_parameters(request('新疆维吾尔自治区','','北屯市',scope='city_seat'))
        self.assertNotEqual(a['sources'][0]['document'],c['sources'][0]['document'])

    def test_agent_uses_a_consistent_hierarchy(self):
        ctx={'profile':'regional_2015','location':{'scope':'township_seat'},'scope_confirmed':True}
        result=run_agent({'message':'查询河北省石家庄市正定县正定镇','context':ctx})
        self.assertEqual(result['status'],'needs_location_confirmation')
        result=run_agent({'message':'查询河北省石家庄市正定县正定镇','context':ctx,'confirm_extracted_location':True})
        self.assertEqual(result['status'],'matched_baseline')
        self.assertEqual(result['result']['matched_location']['province'],'河北省')
        for text in ['北京市和吉林省的朝阳区','河北省昌平区南邵镇','北京市昌平区南邵镇或门头沟区清水镇']:
            self.assertEqual(run_agent({'message':text,'context':ctx,'confirm_extracted_location':True})['status'],'needs_clarification')

    def test_sources_are_retrievable_nationwide_not_only_in_catalog(self):
        meta=catalog()
        provinces={s['province'] for s in meta['knowledge_sections'] if s['document_id']=='gb50011'}
        self.assertEqual(len(provinces),34)
        for province in provinces:
            r=search_sources({'document_id':'gb50011','province':province,'limit':1})
            self.assertEqual(r['status'],'source_results')
        r=run_agent({'action':'sources','source_query':{'document_id':'gb50011','province':'河北省','query':'正定县'}})
        self.assertTrue(r['tool_called'])
        self.assertIn('正定县',r['result']['results'][0]['text'])
        r=match_parameters(request('河北省','石家庄市','正定县',scope='county_center',profile='building_2016'))
        self.assertEqual(r['status'],'needs_source_review')
        self.assertIsNone(r['parameters'])
        self.assertTrue(r['source_lookup']['results'])
        for doc,max_page in [('gb18306',248),('gb50011',526)]:
            r=search_sources({'document_id':doc,'pdf_page':max_page})
            self.assertEqual(r['results'][0]['pdf_page'],max_page)

    def test_source_integrity_facets_and_validation(self):
        with connect() as db:
            self.assertEqual(db.execute('PRAGMA integrity_check').fetchone()[0],'ok')
            self.assertFalse(db.execute('PRAGMA foreign_key_check').fetchall())
            self.assertFalse(db.execute("SELECT id FROM extracted_row WHERE review_status NOT IN ('source_exception') AND location_id NOT IN (SELECT id FROM location_parameter)").fetchall())
            self.assertEqual(db.execute('SELECT count(*) FROM extraction_audit').fetchone()[0],3185)
        r=list_locations({'field':'town','province':'河北省','county':'正定县','limit':2000})
        self.assertIn('正定镇',r['values'])
        self.assertFalse(r['truncated'])
        for bad in [{'limit':True},{'field':'id;DROP TABLE'},{'limit':0}]:
            with self.assertRaises(ValueError): list_locations(bad)
        with self.assertRaises(ValueError): search_sources({'query':'','pdf_page':True})

    def test_rebuild_preserves_match_history(self):
        cache=Path(__file__).resolve().parents[2]/'tmp'/'fortification_sources'
        if not cache.is_dir(): self.skipTest('独立包不含源解析缓存；原项目已验证重建')
        from .build_database import build
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'test.sqlite3'
            build(cache,path)
            req=request('北京市','','昌平区','南邵镇')
            result=match_parameters(req,path)
            ident=save_run(req,result,path)
            build(cache,path)
            with closing(sqlite3.connect(path)) as db:
                self.assertEqual(json.loads(db.execute('SELECT result_json FROM match_run WHERE id=?',(ident,)).fetchone()[0]),result)


class StandaloneHTTPTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        class QuietHandler(Handler):
            def log_message(self,*args): pass
        cls.server=ThreadingHTTPServer(('127.0.0.1',0),QuietHandler)
        cls.thread=threading.Thread(target=cls.server.serve_forever,daemon=True);cls.thread.start()
        cls.base=f'http://127.0.0.1:{cls.server.server_port}'

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown();cls.server.server_close();cls.thread.join(3)

    def test_web_and_query_endpoints(self):
        with urlopen(self.base,timeout=10) as res: self.assertIn('全国设防参数查询',res.read().decode())
        for name,payload in [('locations',{'province':'四川省','field':'county'}),('sources',{'document_id':'gb50011','province':'四川省'}),('agent',{'context':request('河北省','石家庄市','正定县','正定镇')})]:
            req=Request(self.base+'/api/fortification/'+name,data=json.dumps(payload).encode(),headers={'Content-Type':'application/json'})
            with urlopen(req,timeout=10) as res: self.assertEqual(res.status,200)
        req=Request(self.base+'/api/fortification/locations',data=b'{}',headers={'Content-Type':'application/json','Origin':'https://external.invalid'})
        with self.assertRaises(HTTPError) as err: urlopen(req,timeout=10)
        self.assertEqual(err.exception.code,403)

if __name__=='__main__': unittest.main()
