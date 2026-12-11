import json, urllib.request, urllib.error, time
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
head="产地：中国广东普宁（Made in Puning, Guangdong, China）。成分：82% 锦纶，18% 氨纶。洗护：冷水手洗，禁止漂白，悬挂晾干。尺码：S=US XS/EU 70，M=US S/EU 75，L=US M/EU 80。\n"
c["description"]=head+(c.get("description") or "")
st,b=call("PATCH",f"/generations/{g['id']}/content",{"content":c}); print("patch",st)
checks=[]
for i in range(6):
    st,b=call("POST",f"/generations/{g['id']}/compliance"); d=json.loads(b); checks.append({"attempt":i+1,"score":d["score"],"allowed":d["export_allowed"],"counts":d["counts"]})
    print("try",i+1,"score",d["score"],"allowed",d["export_allowed"],d["counts"])
    if d["export_allowed"]: break
    time.sleep(1)
json.dump(checks,open('/tmp/bugu-int/compliance-attempts.json','w'),ensure_ascii=False,indent=2)
json.dump(d,open('/tmp/bugu-int/compliance-final.json','w'),ensure_ascii=False,indent=2)
for ch in d["checks"]:
    if ch["level"]!="pass": print("  ",ch["level"],ch["rule_id"],ch["message"][:120])
pid=g["product_id"]
if d["export_allowed"]:
    st,b=call("POST",f"/products/{pid}/image-set/generate",{"generation_id":g["id"]}); print("gallery",st,len(b),b[:80])
    if st==200: json.dump(json.loads(b),open('/tmp/bugu-int/image-set.json','w'),ensure_ascii=False,indent=2)
    st,b=call("POST",f"/generations/{g['id']}/export"); print("export",st,len(b),b[:60])
    if st==200: open('/tmp/bugu-int/export.zip','wb').write(b)
    st,b=call("GET",f"/products/{pid}/long-image.png"); print("long",st,len(b))
    if st==200: open('/tmp/bugu-int/long-image.png','wb').write(b)
    st,b=call("GET",f"/generations/{g['id']}/detail-page.png"); print("detail",st,len(b))
