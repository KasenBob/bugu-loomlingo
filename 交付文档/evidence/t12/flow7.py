import json, urllib.request, urllib.error, time
BASE="http://127.0.0.1:18000/api/v1"; TOKEN=json.load(open('/tmp/bugu-int/login.json'))["access_token"]
def call(m,p,payload=None):
    h={"Authorization":f"Bearer {TOKEN}"}; d=None
    if payload is not None: h["Content-Type"]="application/json"; d=json.dumps(payload).encode()
    r=urllib.request.Request(BASE+p,data=d,headers=h,method=m)
    try:
        with urllib.request.urlopen(r,timeout=240) as x: return x.status,x.read()
    except urllib.error.HTTPError as e: return e.code,e.read()
gens=json.load(open('/tmp/bugu-int/gens.json')); g=gens[0]
c=dict(g["content"])
head="Dibuat di Puning, Guangdong, China (Made in China). Ukuran: S=US XS/EU 70, M=US S/EU 75, L=US M/EU 80.\n"
c["description"]=head+(c.get("description") or "")
st,b=call("PATCH",f"/generations/{g['id']}/content",{"content":c}); print("patch",st,g["platform"],g["language"])
for i in range(6):
    st,b=call("POST",f"/generations/{g['id']}/compliance"); d=json.loads(b)
    print("try",i+1,d["score"],d["export_allowed"],d["counts"])
    if d["export_allowed"]: break
    time.sleep(1)
print("gen",g["id"])
