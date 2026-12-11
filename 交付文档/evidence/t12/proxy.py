import http.server, http.client, urllib.parse, sys
class H(http.server.BaseHTTPRequestHandler):
    protocol_version="HTTP/1.1"
    def route(self):
        p=self.path
        if p.startswith("/api/") or p.startswith("/media/"):
            host,port="127.0.0.1",18000
        else:
            host,port="127.0.0.1",13001
        return host,port
    def handle_one(self):
        host,port=self.route()
        n=int(self.headers.get("Content-Length") or 0)
        body=self.rfile.read(n) if n else None
        conn=http.client.HTTPConnection(host,port,timeout=300)
        headers={k:v for k,v in self.headers.items() if k.lower() not in ("host","connection")}
        conn.request(self.command,self.path,body=body,headers=headers)
        r=conn.getresponse(); data=r.read()
        self.send_response(r.status)
        for k,v in r.getheaders():
            if k.lower() in ("transfer-encoding","connection","content-length"): continue
            self.send_header(k,v)
        self.send_header("Content-Length",str(len(data)))
        self.end_headers(); self.wfile.write(data)
        conn.close()
    do_GET=do_POST=do_PUT=do_PATCH=do_DELETE=do_HEAD=handle_one
    def log_message(self,*a): pass
http.server.ThreadingHTTPServer(("127.0.0.1",13000),H).serve_forever()
