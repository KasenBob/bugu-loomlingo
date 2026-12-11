import json, urllib.request, urllib.error
BASE="http://127.0.0.1:18000/api/v1"
TOKEN=json.load(open('/tmp/bugu-int/login.json'))["access_token"]
def call(method,path,payload=None,token=TOKEN,timeout=240):
    h={"Authorization":f"Bearer {token}"}; data=None
    if payload is not None: h["Content-Type"]="application/json"; data=json.dumps(payload).encode()
    r=urllib.request.Request(BASE+path,data=data,headers=h,method=method)
    try:
        with urllib.request.urlopen(r,timeout=timeout) as resp: return resp.status,resp.read()
    except urllib.error.HTTPError as e: return e.code,e.read()
gens=json.load(open('/tmp/bugu-int/gens.json'))
g=next(x for x in gens if x["language"]=="zh")
print("gen",g["id"],g["platform"],g["language"],"score",g["compliance_score"])
c=dict(g["content"])
origin="产地：中国广东普宁（Made in Puning, Guangdong, China）。"
if origin not in (c.get("description") or ""):
    c["description"]=(c.get("description") or "")+"\n"+origin
st,b=call("PATCH",f"/generations/{g['id']}/content",{"content":c}); print("patch",st)
st,b=call("POST",f"/generations/{g['id']}/compliance"); d=json.loads(b)
print("compliance",st,"score",d["score"],"allowed",d["export_allowed"],d["counts"])
for ch in d["checks"]:
    if ch["level"]!="pass": print(" ",ch["level"],ch["rule_id"],ch["message"][:100])
pid=g["product_id"]
st,b=call("POST",f"/products/{pid}/image-set/generate",{"generation_id":g["id"]}); print("gallery",st,len(b),b[:120])
if st==200:
    json.dump(json.loads(b),open('/tmp/bugu-int/image-set.json','w'),ensure_ascii=False,indent=2)
st,b=call("POST",f"/generations/{g['id']}/export"); print("export",st,len(b),b[:100])
if st==200:
    open('/tmp/bugu-int/export.zip','wb').write(b)
st,b=call("GET",f"/products/{pid}/long-image.png"); print("long-image",st,len(b))
if st==200: open('/tmp/bugu-int/long-image.png','wb').write(b)
st,b=call("GET",f"/generations/{g['id']}/detail-page.png"); print("detail-page",st,len(b))
if st==200: open('/tmp/bugu-int/detail-page.png','wb').write(b)
st,b=call("GET",f"/generations/{g['id']}/export/listing.txt"); print("listing-file",st,len(b))
