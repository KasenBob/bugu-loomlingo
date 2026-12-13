import json, urllib.request, urllib.error, uuid, mimetypes, time
from pathlib import Path
BASE="http://127.0.0.1:18000/api/v1"; OUT=Path("/tmp/bugu-int")
TOKEN=json.load(open(OUT/"login.json"))["access_token"]
def call(method,path,token=TOKEN,payload=None,file=None,raw_base=None,timeout=240):
    url=(raw_base or BASE)+path; headers={}; data=None
    if token: headers["Authorization"]=f"Bearer {token}"
    if file:
        b=uuid.uuid4().hex; body=b""
        body+=f"--{b}\r\n".encode()+f'Content-Disposition: form-data; name="file"; filename="{file.name}"\r\n'.encode()
        body+=f"Content-Type: {mimetypes.guess_type(file.name)[0] or 'application/octet-stream'}\r\n\r\n".encode()+file.read_bytes()+b"\r\n"
        body+=f"--{b}--\r\n".encode(); headers["Content-Type"]=f"multipart/form-data; boundary={b}"; data=body
    elif payload is not None:
        headers["Content-Type"]="application/json"; data=json.dumps(payload).encode()
    req=urllib.request.Request(url,data=data,headers=headers,method=method)
    try:
        with urllib.request.urlopen(req,timeout=timeout) as r: return r.status,r.read()
    except urllib.error.HTTPError as e: return e.code,e.read()
    except Exception as e: return 0,str(e).encode()

pid="936a949d-77f8-46b8-a27d-38e77a310ddf"
combos=[("tiktok","en","stable"),("shopee","en","social"),("lazada","zh","stable"),("tiktok","zh","promo"),("shopee","id","social")]
attempts=[]; ok_gen=None
for platform,lang,variant in combos:
    t0=time.time(); st,body=call("POST",f"/products/{pid}/generate",payload={"platform":platform,"language":lang,"variant":variant})
    if st!=201: attempts.append((platform,lang,variant,st,"generate-failed")); print("GEN-FAIL",platform,lang,variant,st,body[:200]); continue
    gid=json.loads(body)["id"]; st2,b2=call("POST",f"/generations/{gid}/compliance")
    d=json.loads(b2); attempts.append((platform,lang,variant,st2,d["score"],d["export_allowed"],d["counts"]))
    print(f"GEN {platform}/{lang}/{variant} {time.time()-t0:.1f}s score={d['score']} allowed={d['export_allowed']} {d['counts']}")
    if d["export_allowed"]: ok_gen=gid; break
json.dump(attempts,open(OUT/"generation-attempts.json","w"),ensure_ascii=False,indent=2)
print("chosen:",ok_gen)
if ok_gen:
    st,b=call("POST",f"/products/{pid}/image-set/generate",payload={"generation_id":ok_gen}); print("gallery",st,len(b),b[:200])
    st,b=call("POST",f"/generations/{ok_gen}/export"); print("export",st,len(b),b[:80]);
    if st==200: (OUT/"export.zip").write_bytes(b)
    st,b=call("GET",f"/products/{pid}/long-image.png"); print("long",st,len(b))
    if st==200: (OUT/"long-image.png").write_bytes(b)

# annotation full fields
labels={"category":"文胸","cup":"3/4 杯","strap":"固定","lace":"光面","fabric":"锦纶/氨纶","craft":"无钢圈","style":"无痕","selling_points":"无痕"}
labeler=json.load(open(OUT/"labeler.json"))["access_token"] if (OUT/"labeler.json").exists() else None
# login labeler/reviewer fresh
for name,path in (("labeler1","labeler_token.txt"),("reviewer1","reviewer_token.txt")):
    st,b=call("POST","/auth/login",token=None,payload={"username":name,"password":"Passw0rd-2026"})
    print("login",name,st); (OUT/path).write_bytes(json.loads(b)["access_token"].encode())
LAB=(OUT/"labeler_token.txt").read_text(); REV=(OUT/"reviewer_token.txt").read_text()
st,b=call("PUT",f"/annotations/{pid}",token=LAB,payload={"labels":labels,"notes":"t12 集成验收-全字段"}); print("save",st,len(b))
st,b=call("POST",f"/annotations/{pid}/submit",token=LAB,payload={"labels":labels,"notes":"t12 提交"}); print("submit",st,b[:200])
st,b=call("POST",f"/annotations/{pid}/review",token=REV,payload={"decision":"reviewed","note":"t12 复核通过"}); print("review",st,b[:300])
st,b=call("GET","/annotations/stats",token=REV); print("stats",st,b[:200])
st,b=call("GET","/annotations/queue?status=reviewed",token=REV); print("queue",st,b[:200])
st,b=call("GET","/annotations/export",token=REV); print("jsonl",st,len(b),b[:200]);
if st==200: (OUT/"annotations.jsonl").write_bytes(b)
# media root (mounted at /media on app root)
st,b=call("GET","/media/1ae9e1e44aab42dfb2dbb11d094abef4.jpeg",token=None,raw_base="http://127.0.0.1:18000")
print("media-root",st,len(b),b[:60])
st,b=call("GET","/media/sets/936a949d-77f8-46b8-a27d-38e77a310ddf/a20bab7f39884df7be0955a809975d1d.jpeg",token=None,raw_base="http://127.0.0.1:18000")
print("media-sets",st,len(b))
