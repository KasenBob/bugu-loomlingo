import json, urllib.request, urllib.error
BASE="http://127.0.0.1:18000/api/v1"; TOKEN=json.load(open('/tmp/bugu-int/login.json'))["access_token"]
def call(method,path,payload=None,timeout=240):
    h={"Authorization":f"Bearer {TOKEN}"}; data=None
    if payload is not None: h["Content-Type"]="application/json"; data=json.dumps(payload).encode()
    r=urllib.request.Request(BASE+path,data=data,headers=h,method=method)
    try:
        with urllib.request.urlopen(r,timeout=timeout) as resp: return resp.status,resp.read()
    except urllib.error.HTTPError as e: return e.code,e.read()
gens=json.load(open('/tmp/bugu-int/gens.json')); g=next(x for x in gens if x["language"]=="zh")
c=dict(g["content"])
extra=("\n成分：82% 锦纶，18% 氨纶。洗护：冷水手洗，禁止漂白，悬挂晾干。"
       "\n产地：中国广东普宁（Made in Puning, Guangdong, China）。")
c["description"]=(c.get("description") or "")+extra
c["fabric"]="82% 锦纶 / 18% 氨纶"
c["care"]="冷水手洗，禁止漂白，悬挂晾干"
st,b=call("PATCH",f"/generations/{g['id']}/content",{"content":c}); print("patch",st)
st,b=call("POST",f"/generations/{g['id']}/compliance"); d=json.loads(b)
print("compliance",st,"score",d["score"],"allowed",d["export_allowed"],d["counts"])
for ch in d["checks"]:
    if ch["level"]!="pass": print(" ",ch["level"],ch["rule_id"],ch["message"][:120])
json.dump(d,open('/tmp/bugu-int/compliance-pass.json','w'),ensure_ascii=False,indent=2)
pid=g["product_id"]
if d["export_allowed"]:
    st,b=call("POST",f"/products/{pid}/image-set/generate",{"generation_id":g["id"]}); print("gallery",st,len(b),b[:100])
    if st==200: json.dump(json.loads(b),open('/tmp/bugu-int/image-set.json','w'),ensure_ascii=False,indent=2)
    st,b=call("POST",f"/generations/{g['id']}/export"); print("export",st,len(b),b[:80])
    if st==200: open('/tmp/bugu-int/export.zip','wb').write(b)
    st,b=call("GET",f"/products/{pid}/long-image.png"); print("long",st,len(b))
    if st==200: open('/tmp/bugu-int/long-image.png','wb').write(b)
    st,b=call("GET",f"/generations/{g['id']}/detail-page.png"); print("detail",st,len(b))
    if st==200: open('/tmp/bugu-int/detail-page.png','wb').write(b)
print("genid",g["id"],"pid",pid)
