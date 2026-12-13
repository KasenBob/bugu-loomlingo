"""知识库种子数据（12 条教学示例，覆盖工艺/面料/尺码/合规/平台/洗护）。

【输入】无，纯常量。
【输出】SEED_DOCS：启动时由 init_db/seed 逻辑写入 knowledge_chunks
        （字段 id / doc_id / title / category / content / source）。
【外部 API】无。
【失败回退】纯数据，没有失败路径；内容刻意写"示例"字样，
        防止学生把演示条款当成真实平台政策。
【六步位置】第 3 步 RAG 检索的语料来源；第 4 步合规话术（成分、功效禁用、
        原产地）的引用依据；文案里的"来源"卡片就来自这些 title。
"""

from __future__ import annotations

# 每条知识块三段式：是什么（工艺/面料事实）→ 怎么写（英文表达建议）
# → 红线（不承诺聚拢幅度、不写医疗功效）。这样检索回来既能当事实，
# 也能当合规提示，模型不容易断章取义。
SEED_DOCS = [
    {
        "id": "KN-CRAFT-021",
        "doc_id": "craft-jelly-strip",
        "title": "工艺库 · 果冻条支撑结构",
        "category": "工艺",
        "content": "果冻条是一种弹性支撑条，替代传统钢圈，把压力分散到更大面积；适合日常久穿、通勤和紧身衣场景。表达时强调 supportive lift、no digging，不承诺聚拢幅度。",
        "source": "普宁内衣工艺库 v0.1 · 示例",
    },
    {
        "id": "KN-CRAFT-008",
        "doc_id": "craft-tagless",
        "title": "工艺库 · 无感标签",
        "category": "工艺",
        "content": "无感标签采用转印或热压方式，取消颈后缝制标签，减少刺痒和摩擦；适合敏感肌与长时间穿着。英文可用 tagless、no itchy labels。",
        "source": "普宁内衣工艺库 v0.1 · 示例",
    },
    {
        "id": "KN-FAB-012",
        "doc_id": "fabric-ice-silk",
        "title": "面料库 · 冰丝面料",
        "category": "面料",
        "content": "冰丝面料常见配比为锦纶 82% / 氨纶 18%，克重约 180g/m²，透气量约 312mm/s；手感凉滑、贴身不明显。英文写 ice-silk 或 cool-to-touch，不写医疗功效。",
        "source": "普宁面料检测库 v0.1 · 示例",
    },
    {
        "id": "KN-FAB-018",
        "doc_id": "fabric-lace-mesh",
        "title": "面料库 · 蕾丝与网纱",
        "category": "面料",
        "content": "蕾丝花边用于杯沿和侧翼，网纱用于透气与轻量；注意花边边缘的扎肤风险，敏感款优先软蕾丝或无痕冰丝。英文用 soft lace trim、breathable mesh。",
        "source": "普宁面料检测库 v0.1 · 示例",
    },
    {
        "id": "KN-SIZE-003",
        "doc_id": "size-asia-sea",
        "title": "尺码库 · 亚洲→东南亚换算",
        "category": "尺码",
        "content": "东南亚市场沿用亚洲尺码，但不同平台尺码表口径不同；listing 必须同时给下胸围和胸围厘米数，并注明测量方式。不要只写 S/M/L。",
        "source": "普宁内衣尺码库 v0.1 · 示例",
    },
    {
        "id": "KN-SIZE-007",
        "doc_id": "size-measure",
        "title": "尺码库 · 下胸围与罩杯测量",
        "category": "尺码",
        "content": "下胸围测肋骨一圈，胸围测乳房最丰满处；两者差值对应罩杯。详情页写清 Measure your underbust and bust，避免退货。",
        "source": "普宁内衣尺码库 v0.1 · 示例",
    },
    {
        "id": "KN-SIZE-011",
        "doc_id": "size-women-waist-hip",
        "title": "尺码库 · 女裤腰围/臀围换算",
        "category": "尺码",
        "content": "女裤/内裤按腰围与臀围厘米数选码：腰围量腰部最细处，臀围量臀部最丰满处；listing 必须同时给出两列并注明测量方式，不要只写 S/M/L。",
        "source": "普宁内衣尺码库 v0.1 · 示例",
    },
    {
        "id": "KN-COMP-001",
        "doc_id": "compliance-composition",
        "title": "合规库 · 成分标签",
        "category": "合规",
        "content": "成分必须写纤维名称与百分比，例如 Nylon 82% / Spandex 18%；与检测报告和洗标一致。缺少百分比会被平台判定信息不完整。",
        "source": "跨境合规库 v0.1 · 示例",
    },
    {
        "id": "KN-COMP-002",
        "doc_id": "compliance-claims",
        "title": "合规库 · 功效宣称禁用词",
        "category": "合规",
        "content": "内衣类目避免治疗、医用、抗菌、减肥、丰胸、永久、100% 等表述；push-up、lift、聚拢在印尼站要弱化为 supportive fit / comfort fit，不做身材承诺。",
        "source": "跨境合规库 v0.1 · 示例",
    },
    {
        "id": "KN-COMP-003",
        "doc_id": "compliance-origin",
        "title": "合规库 · 原产地与认证",
        "category": "合规",
        "content": "出口 listing 建议标注 Made in Puning, Guangdong, China；印尼站如涉及 SNI、清真等认证，需另附证书编号，不能用“已认证”代替具体证书。",
        "source": "跨境合规库 v0.1 · 示例",
    },
    {
        "id": "KN-PLAT-001",
        "doc_id": "platform-tiktok",
        "title": "平台规则 · TikTok Shop",
        "category": "平台",
        "content": "TikTok Shop 标题建议不超过 80 字符，卖点 3–5 条，主图 1:1 或 3:4；文案要有口播感、场景化，避免绝对化和功效承诺。",
        "source": "平台规则摘要 v0.1 · 以后台为准",
    },
    {
        "id": "KN-PLAT-002",
        "doc_id": "platform-shopee",
        "title": "平台规则 · Shopee",
        "category": "平台",
        "content": "Shopee 标题建议不超过 120 字符，属性要填完整，尺码表和成分是重点；关键词覆盖比口播感更重要，避免堆砌重复词。",
        "source": "平台规则摘要 v0.1 · 以后台为准",
    },
    {
        "id": "KN-CARE-001",
        "doc_id": "care-wash",
        "title": "洗护库 · 内衣洗护标识",
        "category": "洗护",
        "content": "内衣建议手洗冷水、不可漂白、阴凉处晾干；英文写 Hand wash cold / Do not bleach / Line dry。洗护信息缺失会影响平台属性完整度。",
        "source": "普宁内衣工艺库 v0.1 · 示例",
    },
]
