import json
from pathlib import Path

BASE = Path(__file__).resolve().parent
items = [json.loads(line) for line in (BASE / "sample.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
labels = {
    "Product": "产品", "Craft": "工艺", "Cup": "杯型", "Fabric": "面料",
    "Feature": "卖点", "Scenario": "场景", "Fit": "版型", "Gusset": "裆部",
}
titles = {
    "kg-bra-0001": "文胸 · 正常句",
    "kg-men-0001": "男裤 · 正常句",
    "kg-bra-neg-0001": "文胸 · 否定句",
}
notes = {
 "kg-bra-0001": "<b>怎么读这句话</b><ul><li>“文胸”是 <b>产品</b>；“无钢圈、果冻条”是 <b>工艺</b>；“锦纶82%、氨纶18%”是 <b>面料</b>。</li><li>“文胸 —使用工艺→ 无钢圈”不是属性表，而是一条有方向的 <b>关系</b>。</li><li>“果冻条 —卖点→ 支撑”说明卖点可以挂在某个工艺上。</li><li>“通勤”是 <b>场景</b>，对应 <code>SUITABLE_FOR</code>。</li></ul>",
 "kg-men-0001": "<b>怎么读这句话</b><ul><li>“内裤”是 <b>产品</b>；“平角”是 <b>版型</b>；“U凸囊袋”是 <b>裆部</b>。</li><li>“莫代尔95%、氨纶5%”是两个 <b>面料</b> 实体，各连一条 <code>HAS_FABRIC</code>。</li><li>“久坐”是 <b>场景</b>；“不勒”是 <b>卖点</b>。</li><li>男裤没有杯型/肩带/花边，所以不要出现 <code>HAS_CUP</code>。</li></ul>",
 "kg-bra-neg-0001": "<b>为什么单独要否定样本</b><ul><li>“有钢圈”是正常工艺事实；“不是无钢圈”里的“无钢圈”是 <b>被否定</b> 的。</li><li>“含棉95%”是事实；“不是纯棉”里的“纯棉”同样被否定。</li><li>实体和关系上的 <code>negated=true</code> 必须保留；否则模型会把“不是纯棉”学成“纯棉”。</li></ul>",
}
payload = []
for it in items:
    payload.append({
        **it,
        "title": titles.get(it["id"], it["id"]),
        "note": notes.get(it["id"], ""),
        "pretty": json.dumps(it, ensure_ascii=False, indent=2),
    })

html = '''<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>布谷织译 · 一条训练数据长什么样</title>
<style>
:root{
  --ink:#142b27; --muted:#5d6f6b; --line:#d8e4e0; --bg:#f4f7f6; --card:#fff;
  --green:#0f6b5c; --green-soft:#e7f3ef; --gold:#b9852e; --red:#c4554f;
  --product:#0f6b5c; --craft:#b9852e; --cup:#3d78c9; --fabric:#7a5af8;
  --feature:#d45c7c; --scenario:#2a9d8f; --fit:#8a6d3b; --gusset:#d9742b;
}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;line-height:1.6}
.hero{padding:44px 22px 26px;background:linear-gradient(160deg,#eef7f4 0%,#f7f8f4 58%,#faf6ec 100%);border-bottom:1px solid var(--line)}
.wrap{max-width:1180px;margin:0 auto}
.kicker{font-size:12px;letter-spacing:.16em;color:var(--green);font-weight:700}
h1{font-size:34px;line-height:1.2;margin:10px 0 8px}
.sub{color:var(--muted);max-width:820px}
.legend{display:flex;flex-wrap:wrap;gap:8px;margin-top:18px}
.legend span{font-size:12px;padding:4px 9px;border-radius:999px;background:#fff;border:1px solid var(--line);color:var(--ink)}
.tabs{display:flex;flex-wrap:wrap;gap:8px;margin:20px 0 0}
.tab{border:1px solid var(--line);background:#fff;color:var(--ink);border-radius:10px;padding:9px 14px;font-size:14px;cursor:pointer}
.tab.active{background:var(--green);color:#fff;border-color:var(--green)}
main{padding:24px 22px 60px}
.panel{display:none}
.panel.active{display:block}
.grid{display:grid;grid-template-columns:minmax(0,1.65fr) minmax(280px,.95fr);gap:18px;align-items:start}
.card{background:var(--card);border:1px solid var(--line);border-radius:16px;padding:20px;box-shadow:0 3px 14px rgba(15,107,92,.04)}
.card h2{font-size:17px;margin:0 0 6px}
.hint{font-size:12px;color:var(--muted);margin:0 0 14px}
.text{font-size:22px;line-height:2.3;letter-spacing:.02em;word-break:break-word}
.ent{position:relative;padding:5px 2px 6px;border-radius:6px;cursor:pointer;border-bottom:3px solid currentColor;transition:.15s;background:color-mix(in srgb,currentColor 13%,white)}
.ent sup{font-size:10px;margin-left:2px;vertical-align:super;font-weight:700;letter-spacing:0}
.ent:hover,.ent.selected{background:color-mix(in srgb,currentColor 26%,white)}
.ent.negated{text-decoration:line-through;text-decoration-thickness:2px}
.ent.negated::after{content:"¬";font-size:12px;margin-left:1px}
.t-Product{color:var(--product)}.t-Craft{color:var(--craft)}.t-Cup{color:var(--cup)}.t-Fabric{color:var(--fabric)}.t-Feature{color:var(--feature)}.t-Scenario{color:var(--scenario)}.t-Fit{color:var(--fit)}.t-Gusset{color:var(--gusset)}
.rel-list{display:flex;flex-direction:column;gap:9px;margin-top:12px}
.rel{display:flex;align-items:center;gap:7px;flex-wrap:wrap;padding:9px 10px;border:1px solid var(--line);border-radius:10px;font-size:13px;background:#fff;cursor:pointer;transition:.15s}
.rel:hover,.rel.selected{border-color:var(--green);background:var(--green-soft)}
.rel.negated{opacity:.72}
.chip{padding:2px 7px;border-radius:6px;background:#f1f5f4;font-weight:600}
.arrow{color:var(--gold);font-weight:700}
.arrow small{display:block;font-size:10px;color:var(--muted);text-align:center;font-weight:400}
.neg-tag{font-size:11px;color:var(--red);border:1px solid #f0c9c6;background:#fff4f3;border-radius:999px;padding:1px 6px}
details{margin-top:14px;border-top:1px dashed var(--line);padding-top:10px}
summary{cursor:pointer;font-weight:600;font-size:13px;color:var(--green)}
pre{background:#0f1c19;color:#dcefe8;border-radius:10px;padding:12px;overflow:auto;font-size:12px;line-height:1.65}
.bio{display:flex;flex-wrap:wrap;gap:3px;margin-top:10px}
.bio span{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:11px;border:1px solid var(--line);border-radius:5px;padding:2px 4px;background:#fff}
.bio span b{display:block;color:var(--green);font-size:10px}
.steps{display:grid;grid-template-columns:repeat(3,1fr);gap:12px;margin-top:18px}
.step{background:#fff;border:1px solid var(--line);border-radius:12px;padding:14px}
.step b{color:var(--green);display:block;margin-bottom:4px}
.two{display:grid;grid-template-columns:1fr 1fr;gap:14px;margin-top:22px}
.good,.bad{border-radius:12px;padding:14px 16px;border:1px solid var(--line);background:#fff}
.good{border-left:5px solid var(--green)}.bad{border-left:5px solid var(--red)}
.good b{color:var(--green)}.bad b{color:var(--red)}
.note{margin-top:16px;background:#f7f9f2;border-left:4px solid var(--gold);border-radius:8px;padding:12px 14px;font-size:13px;color:#31413d}
.note b{color:#7a5a1d}.note ul{margin:6px 0 0 18px;padding:0}.note li{margin:3px 0}
.foot{margin-top:18px;color:var(--muted);font-size:12px}
@media(max-width:820px){.grid{grid-template-columns:1fr}.steps,.two{grid-template-columns:1fr}h1{font-size:27px}.text{font-size:19px}}
@media print{body{background:#fff}.hero{background:#fff}.tab,.tabs{display:none}.panel{display:block!important;page-break-inside:avoid}}
</style>
</head>
<body>
<header class="hero"><div class="wrap">
  <div class="kicker">Bugu KG Extractor · 标注示例</div>
  <h1>一条训练数据 = 一句话 + 实体 + 关系</h1>
  <p class="sub">这不是“8 个属性表”。模型要学的是：从自然语言里找到实体，再判断实体之间是什么关系。点一个实体，右边会亮相关关系。</p>
  <div class="legend">
    <span>产品 Product</span><span>工艺 Craft</span><span>杯型 Cup</span><span>面料 Fabric</span>
    <span>卖点 Feature</span><span>场景 Scenario</span><span>版型 Fit</span><span>裆部 Gusset</span>
  </div>
  <div class="tabs" id="tabs"></div>
</div></header>
<main class="wrap" id="main"></main>
<script>
const DATA = __DATA__;
const TYPE_LABEL = __TYPE_LABEL__;
const esc = s => s.replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const label = t => TYPE_LABEL[t] || t;
function renderText(it){
  const ents = [...it.entities].sort((a,b)=>a.start-b.start||a.end-b.end);
  let out=''; let pos=0;
  for(const e of ents){
    if(e.start>pos) out += esc(it.text.slice(pos,e.start));
    out += `<span class="ent t-${e.type}${e.negated?' negated':''}" data-id="${e.id}">${esc(it.text.slice(e.start,e.end))}<sup>${esc(label(e.type))}</sup></span>`;
    pos=e.end;
  }
  out += esc(it.text.slice(pos));
  return out;
}
function renderRel(it){
  return it.relations.map((r,i)=>{
    const h=it.entities.find(e=>e.id===r.head), t=it.entities.find(e=>e.id===r.tail);
    return `<div class="rel${r.negated?' negated':''}" data-head="${r.head}" data-tail="${r.tail}">
      <span class="chip t-${h.type}">${esc(h.text)}</span>
      <span class="arrow"><small>${esc(r.relation)}</small>→</span>
      <span class="chip t-${t.type}">${esc(t.text)}</span>
      ${r.negated?'<span class="neg-tag">否定</span>':''}
    </div>`;
  }).join('');
}
function renderBio(it){
  const map={};
  for(const e of it.entities) for(let i=e.start;i<e.end;i++) map[i]=(i===e.start?'B-':'I-')+e.type;
  let out='';
  for(let i=0;i<it.text.length;i++){
    if(it.text[i].trim()==='') continue;
    out += `<span>${esc(it.text[i])}<b>${map[i]||'O'}</b></span>`;
  }
  return out;
}
function render(){
  const tabs=document.getElementById('tabs'), main=document.getElementById('main');
  tabs.innerHTML = DATA.map((it,i)=>`<button class="tab${i===0?' active':''}" data-i="${i}">${esc(it.title)}</button>`).join('');
  main.innerHTML = DATA.map((it,i)=>`
    <section class="panel${i===0?' active':''}" data-i="${i}">
      <div class="grid">
        <div class="card">
          <h2>${esc(it.id)} <span style="font-weight:400;color:var(--muted);font-size:12px">${esc(it.source)} · ${esc(it.split)}</span></h2>
          <p class="hint">高亮 = 实体；下标 = 实体类型；带删除线 = 否定。</p>
          <div class="text" data-text>${renderText(it)}</div>
          <div class="note">${it.note}</div>
          <details><summary>展开：对应 JSONL</summary><pre>${esc(it.pretty)}</pre></details>
        </div>
        <div class="card">
          <h2>实体之间是什么关系</h2>
          <p class="hint">箭头：头实体 → 尾实体；关系名必须来自 ontology。</p>
          <div class="rel-list" data-rels>${renderRel(it)}</div>
          <details><summary>训练时：模型看到的 BIO 标签</summary><div class="bio" data-bio>${renderBio(it)}</div></details>
        </div>
      </div>
    </section>`).join('');
  tabs.querySelectorAll('.tab').forEach(b=>b.addEventListener('click',()=>{
    tabs.querySelectorAll('.tab').forEach(x=>x.classList.remove('active')); b.classList.add('active');
    main.querySelectorAll('.panel').forEach(p=>p.classList.toggle('active', p.dataset.i===b.dataset.i));
  }));
  main.querySelectorAll('.panel').forEach(p=>{
    p.querySelectorAll('.ent').forEach(el=>el.addEventListener('click',()=>{
      const id=el.dataset.id; const on=el.classList.toggle('selected');
      p.querySelectorAll('.ent').forEach(x=>{ if(x!==el) x.classList.remove('selected'); });
      p.querySelectorAll('.rel').forEach(r=>{
        const hit = on && (r.dataset.head===id || r.dataset.tail===id);
        r.classList.toggle('selected', hit);
      });
    }));
  });
}
render();
</script>
<div class="wrap">
  <div class="steps">
    <div class="step"><b>1. 圈实体</b>找出产品、工艺、面料、卖点、场景等；每个词要有类型和字符起止。</div>
    <div class="step"><b>2. 连关系</b>给两个实体定方向：产品—使用工艺→无钢圈；关系名必须来自本体。</div>
    <div class="step"><b>3. 存 JSONL</b>一行一条，保留原文、实体、关系；按商品切 train / dev / test。</div>
  </div>
  <div class="two">
    <div class="good"><b>好数据</b><p>完整句子 + 上下文 + 实体边界 + 关系 + 否定/困难样本；模型能学到了解语义，而不是背属性表。</p></div>
    <div class="bad"><b>坏数据</b><p>只有“面料：锦纶82%”这种属性表，或“无钢圈→无钢圈”这种无上下文短句；模型学不到抽取能力。</p></div>
  </div>
  <p class="foot">数据与规范：apps/api/scripts/kg/assets/model/sample.jsonl、数据规范.md；本体：apps/api/app/data/kg/ontology.json。本页是离线标注教学示例，不是生产页面。</p>
</div>
</body>
</html>'''
html = html.replace('__DATA__', json.dumps(payload, ensure_ascii=False)).replace('__TYPE_LABEL__', json.dumps(labels, ensure_ascii=False))
(BASE / '标注示例.html').write_text(html, encoding='utf-8')
print('written', (BASE / '标注示例.html').stat().st_size)
