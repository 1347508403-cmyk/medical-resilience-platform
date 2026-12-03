"""Launch the medical-only edition using its bundled Windows runtime."""
from pathlib import Path
import argparse
import json
import os
import socket
import sys
import threading
import time
from urllib.request import urlopen
import webbrowser

ROOT = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', type=int, default=4191)
    parser.add_argument('--no-browser', action='store_true')
    args = parser.parse_args()
    if not 1024 <= args.port <= 65505:
        raise ValueError('Port must be 1024-65505')
    os.chdir(ROOT)
    settings = ROOT / '助手配置.json'
    if settings.is_file():
        config = json.loads(settings.read_text(encoding='utf-8-sig'))
        for key in ('MEDICAL_AGENT_API_KEY', 'MEDICAL_AGENT_API_BASE', 'MEDICAL_AGENT_MODEL'):
            if config.get(key):
                os.environ[key] = str(config[key])
    from backend import server
    server.STORE.mkdir(parents=True, exist_ok=True)
    server.get_case_service().reconcile_interrupted()
    httpd = None
    for port in range(args.port, args.port + 30):
        try:
            httpd = server.PlatformHTTPServer(('127.0.0.1', port), server.Handler)
            break
        except OSError as exc:
            if exc.errno not in (98, 10048) and getattr(exc, 'winerror', None) != 10048:
                raise
    if httpd is None:
        raise RuntimeError('No free port; run start.cmd --port 4250')
    (ROOT / 'logs').mkdir(exist_ok=True)
    sys.stderr = (ROOT / 'logs/server.log').open('a', encoding='utf-8', buffering=1)
    url = f'http://127.0.0.1:{port}/index.html?view=cases&system=medical'
    print('医疗系统独立版。请保留此窗口，关闭窗口或按 Ctrl+C 可停止服务。', flush=True)
    print('平台地址：' + url, flush=True)
    def ready():
        for _ in range(100):
            try:
                with urlopen(f'http://127.0.0.1:{port}/api/health', timeout=1) as r:
                    health = json.load(r)
                if health.get('systems') == ['medical']:
                    print('平台已就绪：' + url, flush=True)
                    if not args.no_browser:
                        webbrowser.open(url)
                    return
            except OSError:
                pass
            time.sleep(.2)
        print('请查看 logs/server.log。', flush=True)
    threading.Thread(target=ready, daemon=True).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print('平台已停止。', flush=True)
    finally:
        httpd.server_close()
        server.executor.shutdown(wait=True)
        server.road_executor.shutdown(wait=True)
        server.building_executor.shutdown(wait=True)


if __name__ == '__main__':
    try:
        main()
    except Exception:
        import traceback
        traceback.print_exc()
        print('启动失败；请查看窗口错误或 logs/server.log。', flush=True)
        raise SystemExit(1)
