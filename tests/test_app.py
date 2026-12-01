import argparse
import hashlib
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from app import Server, slug, qr_png

class Integration(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        cfg = argparse.Namespace(ip="127.0.0.1", data=self.tmp.name, mode="hcc", cert=None)
        self.server = Server(("127.0.0.1", 0), cfg)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.url = self.server.url
    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.tmp.cleanup()
    def post(self, path, data=None, headers=None):
        body = data if isinstance(data, bytes) else json.dumps(data or {}).encode()
        req = urllib.request.Request(self.url+path, data=body, headers=headers or {})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.load(r)
        except urllib.error.HTTPError as e:
            return e.code, json.load(e)
    def test_workflow(self):
        self.assertEqual(self.post("/api/new")[0],403)
        code, j = self.post("/api/new",headers={"X-Admin":self.server.admin})
        self.assertEqual(code,200)
        token = j["url"].split("#")[1]
        h = {"X-Session":token}
        self.assertEqual(self.post("/api/start",{"name":"Nguyễn Văn A"},h)[0],200)
        data=b"example"
        uh=dict(h,**{"X-Filename":"..%2Ftest.txt","X-File-ID":"a"*32})
        code,j=self.post("/api/upload",data,uh)
        self.assertEqual(code,200)
        self.assertEqual(j["sha256"],hashlib.sha256(data).hexdigest())
        self.assertEqual(self.post("/api/upload",data,uh)[0],200)
        bad=dict(h,**{"X-Filename":"test.exe","X-File-ID":"b"*32})
        self.assertEqual(self.post("/api/upload",data,bad)[0],415)
        code,j=self.post("/api/finish",{},h)
        self.assertEqual(code,200)
        self.assertEqual(j["count"],1)
        manifests=list(Path(self.tmp.name).rglob("manifest.json"))
        self.assertEqual(len(manifests),1)
        self.assertEqual(self.post("/api/start",{"name":"X"},h)[0],403)
    def test_slug_qr(self):
        self.assertEqual(slug("Đặng Văn A"),"Dang_Van_A")
        self.assertTrue(qr_png("https://example.org").startswith("iVBOR"))
    def test_revoke(self):
        _,j=self.post("/api/new",headers={"X-Admin":self.server.admin})
        self.assertEqual(self.post("/api/revoke",headers={"X-Admin":self.server.admin})[0],200)
        self.assertEqual(self.post("/api/start",{"name":"X"},{"X-Session":j["url"].split("#")[1]})[0],403)

if __name__ == "__main__":
    unittest.main()
