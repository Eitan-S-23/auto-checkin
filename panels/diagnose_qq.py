"""Read public login scripts without any account credentials."""
import re
from urllib.parse import urljoin, urlsplit
from curl_cffi import requests
for domain in ("railgun.info", "glados.cloud"):
    origin = "https://" + domain
    try:
        response = requests.get(origin + "/login", impersonate="chrome124", timeout=20)
        print("DIAG public login", domain, "HTTP", response.status_code, flush=True)
        for marker in ("/api/authorization", "/api/login"):
            index = response.text.find(marker)
            if index >= 0:
                print("DIAG public inline protocol", domain, marker, response.text[max(0,index-120):index+450], flush=True)
        sources = re.findall(r'<script[^>]+src=["\']([^"\']+)', response.text)
        print("DIAG page title", domain, re.findall(r"<title>(.*?)</title>", response.text, re.S), flush=True)
        print("DIAG public script sources", domain, sources, flush=True)
        for source in sources[-8:]:
            url = urljoin(origin, source)
            if urlsplit(url).scheme != "https":
                continue
            if "app.bundle.js" not in url:
                continue
            fetched = requests.get(url, impersonate="chrome124", timeout=20)
            script = fetched.text
            print("DIAG bundle", domain, "HTTP", fetched.status_code, "bytes", len(script), flush=True)
            for variable in set(re.findall(r"site:([A-Za-z_$][A-Za-z0-9_$]*)", script)):
                for match in list(re.finditer(r"(?<![A-Za-z0-9_$])" + re.escape(variable) + r"=", script))[:4]:
                    print("DIAG site definition", domain, script[match.start():match.start()+240], flush=True)
            for marker in ("baseURL", '"glados.network"', '"railgun.info"'):
                index = script.find(marker)
                if index >= 0:
                    print("DIAG public protocol", domain, marker, script[max(0,index-200):index+600], flush=True)
    except Exception as error:
        print("DIAG public fetch failed", domain, type(error).__name__, flush=True)
