"""Local, standard-library-only entry point: python -m backend.fortification.web."""
from __future__ import annotations
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import shutil
import threading
import webbrowser
from urllib.parse import urlparse,parse_qs

from .agent import run_agent
from .matcher import DEFAULT_DB, catalog, connect, match_parameters
from .knowledge import list_locations,search_sources

class Handler(BaseHTTPRequestHandler):
    db_path=DEFAULT_DB

    def trusted(self):
        if self.headers.get('Host') not in (f'127.0.0.1:{self.server.server_port}',f'localhost:{self.server.server_port}'): return False
        origin=self.headers.get('Origin')
        return not origin or origin in (f'http://127.0.0.1:{self.server.server_port}',f'http://localhost:{self.server.server_port}')

    def send_json(self,value,status=200):
        body=json.dumps(value,ensure_ascii=False,allow_nan=False).encode()
        self.send_response(status);self.send_header('Content-Type','application/json; charset=utf-8')
        self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)

    def do_GET(self):
        if not self.trusted(): return self.send_json({'error':'仅允许本机同源访问'},403)
        parsed=urlparse(self.path)
        if parsed.path=='/':
            body=Path(__file__).with_name('web.html').read_bytes()
            self.send_response(200);self.send_header('Content-Type','text/html; charset=utf-8')
            self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
        elif parsed.path=='/api/fortification/catalog': self.send_json(catalog(self.db_path))
        elif parsed.path=='/source.pdf':
            doc=parse_qs(parsed.query).get('document_id',[''])[0]
            with connect(self.db_path) as db:
                row=db.execute('SELECT original_path FROM standard_document WHERE id=?',(doc,)).fetchone()
            if not row or not Path(row[0]).is_file(): return self.send_json({'error':'本机找不到原PDF；可查看下方已入库的原文，或按使用说明找到原PDF。'},404)
            path=Path(row[0])
            self.send_response(200);self.send_header('Content-Type','application/pdf')
            self.send_header('Content-Length',str(path.stat().st_size));self.end_headers()
            with path.open('rb') as stream: shutil.copyfileobj(stream,self.wfile)
        else: self.send_json({'error':'未找到页面'},404)

    def do_POST(self):
        if not self.trusted() or self.headers.get('Content-Type','').split(';')[0]!='application/json':
            return self.send_json({'error':'仅允许本机同源JSON请求'},403)
        try:
            size=int(self.headers.get('Content-Length','0'))
            if not 0<size<=1024*1024: raise ValueError('请求大小须在1MB以内')
            payload=json.loads(self.rfile.read(size))
            endpoints={'agent':run_agent,'match':match_parameters,'sources':search_sources,'locations':list_locations}
            prefix='/api/fortification/'
            name=urlparse(self.path).path.removeprefix(prefix)
            if name not in endpoints: return self.send_json({'error':'接口不存在'},404)
            self.send_json(endpoints[name](payload,self.db_path))
        except (ValueError,TypeError,OSError) as exc: self.send_json({'error':str(exc)},400)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port',type=int,default=4176)
    parser.add_argument('--db',type=Path,default=DEFAULT_DB)
    parser.add_argument('--open-browser',action='store_true',help='启动后打开本机浏览器')
    args=parser.parse_args()
    Handler.db_path=args.db
    server=ThreadingHTTPServer(('127.0.0.1',args.port),Handler)
    print(f'全国设防参数查询已启动：http://127.0.0.1:{server.server_port}\n关闭本窗口或按 Ctrl+C 停止。',flush=True)
    if args.open_browser:
        opener=threading.Timer(0.3,webbrowser.open,args=(f'http://127.0.0.1:{server.server_port}',))
        opener.daemon=True
        opener.start()
    try: server.serve_forever()
    except KeyboardInterrupt: pass
    finally: server.server_close()

if __name__=='__main__': main()
