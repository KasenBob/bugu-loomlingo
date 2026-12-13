"""哈希向量（feature hashing）：零依赖的确定性文本向量，让 RAG 真的能跑。

【输入】任意文本（商品查询串或知识块内容）。
【输出】1536 维、L2 归一化后的 float 列表，可直接存 pgvector 列并做余弦检索。
【外部 API】无。用 blake2b 把 token 映射到固定维度，同一文本永远得到同一向量，
        因此离线、无 Key、可单测；教学项目先用它，后面换成 bge-m3 /
        Qwen-Embedding 时维度和表结构都不用改。
【失败回退】空文本返回全零向量（不做归一化，避免除零），
        余弦距离仍有定义，不会抛异常。
【六步位置】第 3 步「生成内容」的 RAG 检索依赖它：query 和知识块必须
        用同一套向量化方法，否则相似度没有意义。
"""

from __future__ import annotations

import hashlib
import math
import re

# 维度固定 1536：与 knowledge_chunks.embedding 列定义、pgvector 索引一致；
# 换模型时只要维度不变，历史向量仍能查（语义会漂移，需重灌数据）。
EMBEDDING_DIM = 1536
# 简易分词：英文/数字/百分号按词，中文按单字。
# 没有引入分词库，是为了让嵌入过程完全确定、可复现。
_TOKEN_RE = re.compile(r"[a-z0-9%]+|[\u4e00-\u9fff]")


# 中文额外取相邻 bigram（权重 0.6）：单字"蕾"/"丝"区分度低，
# bigram"蕾丝"能把命中率拉回来；权重低于单词，因为 bigram 噪声更大。
def _tokens(text: str) -> list[tuple[str, float]]:
    """
    把文本切成检索 token：英文按词、中文按字并补相邻 bigram。

    参数：text —— 任意文本。
    返回：list[(token, 权重)]；中文 bigram 权重低于单字，减少噪音。
    回退：不抛异常，空文本返回 []。
    流程：第3步 生成内容（哈希向量前置）。
    """
    lower = text.lower()
    tokens = _TOKEN_RE.findall(lower)
    chinese = [token for token in tokens if len(token) == 1 and "\u4e00" <= token <= "\u9fff"]
    bigrams = [chinese[index] + chinese[index + 1] for index in range(len(chinese) - 1)]
    return [(token, 1.0) for token in tokens] + [(token, 0.6) for token in bigrams]


# 标准 hashing trick：
# blake2b(token) 前 4 字节决定落点、第 5 字节决定正负号——
# 带符号累加能抵消部分哈希碰撞带来的系统性偏置；
# 最后 L2 归一化，使余弦相似度等价于点积，pgvector 计算更快。
def embed_text(text: str) -> list[float]:
    """
    生成 1536 维确定性本地向量（hashing trick），供 pgvector 余弦检索。

    参数：text —— 任意文本。
    返回：list[float]，长度 1536，已 L2 归一化（零文本返回全 0）。
    回退：不依赖外部 embedding API，不会超时/限流；后续换 bge-m3 时维度与表结构不变。
    流程：第3步 生成内容（RAG 检索）。
    """
    vector = [0.0] * EMBEDDING_DIM
    for token, weight in _tokens(text):
        digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
        index = int.from_bytes(digest[:4], "big") % EMBEDDING_DIM
        sign = 1.0 if digest[4] % 2 == 0 else -1.0
        vector[index] += sign * weight

    norm = math.sqrt(sum(value * value for value in vector))
    if norm == 0:
        return vector
    return [value / norm for value in vector]
