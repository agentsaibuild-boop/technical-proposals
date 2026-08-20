"""Лексикално търсене (BM25) с токенизатор за български.

Допълва семантичното търсене: dense embeddings хващат смисъла, но се
представят зле по точни идентификатори — „чл. 137", „БДС EN 1090-2",
номера на позиции от КСС, количества. BM25 ги хваща точно.

Реализацията е самостоятелна (без външна зависимост) — корпусът е в
паметта, а формулата е стандартната BM25 Okapi.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field

# Дума = кирилица/латиница/цифри. Точката се пази вътре в токени като
# „чл.137" НЕ се пази — „чл" и „137" са два токена и това е по-добре:
# документът може да пише „чл. 137", „чл.137" или „член 137".
_WORD_RE = re.compile(r"[0-9]+|[a-zA-Zа-яА-Яѝ]+", re.UNICODE)

# Наставки за леко стеблуване. Българският е силно флективен — без това
# „изискване", „изисквания" и „изискванията" са три различни токена и
# заявката не намира документа. Отглаголните съществителни на -не/-ние са
# гръбнакът на този жанр (изпълнение, въвеждане, изискване), затова са тук.
# Сортират се по дължина при зареждане — редът в литерала няма значение.
_SUFFIXES = tuple(sorted(
    (
        "нията", "нието", "ните", "нето", "ния", "ние", "не",
        "ите", "ята", "ата", "ето", "ото", "ове", "ови", "ият",
        "ия", "ът", "ем", "ам", "аш", "ат",
        "а", "о", "е", "и", "я",
        # „та"/„то"/„те" нарочно ги няма: те изяждат съгласна от корена
        # („работа" → „рабо"), а членуваните форми и без това се хващат от
        # по-дългите „ата"/„ето"/„ите".
    ),
    key=len,
    reverse=True,
))

# Под тази дължина на остатъка не се реже — иначе къси думи се сливат
# („вода" и „воден" биха станали едно).
_MIN_STEM = 4


# Форми, при които се маха САМО определителният член „та". Ако „ността"
# влезеше в общия списък, тя щеше да отреже и корена: „безопасността" →
# „безопас", а голата форма „безопасност" остава цяла и двете се разминават.
# Съществителните на -ност (безопасност, дейност, отговорност, стойност)
# са всекидневни в този жанр.
_ARTICLE_ONLY = ("ността", "стта", "щта")


def stem(token: str) -> str:
    """Леко стеблуване. Токени с цифри се връщат непроменени."""
    if any(ch.isdigit() for ch in token):
        return token
    for form in _ARTICLE_ONLY:
        if token.endswith(form) and len(token) - 2 >= _MIN_STEM:
            return token[:-2]
    for suffix in _SUFFIXES:
        if token.endswith(suffix) and len(token) - len(suffix) >= _MIN_STEM:
            return token[: -len(suffix)]
    return token


def tokenize(text: str) -> list[str]:
    """Текст → списък от стеблувани токени с малки букви."""
    return [stem(m.group(0).lower()) for m in _WORD_RE.finditer(text)]


@dataclass
class BM25:
    """BM25 Okapi индекс над корпус в паметта."""

    k1: float = 1.5
    b: float = 0.75

    _docs: list[list[str]] = field(default_factory=list)
    _freqs: list[Counter] = field(default_factory=list)
    _df: Counter = field(default_factory=Counter)
    _avgdl: float = 0.0

    @classmethod
    def build(cls, documents: list[str], k1: float = 1.5, b: float = 0.75) -> "BM25":
        index = cls(k1=k1, b=b)
        for text in documents:
            tokens = tokenize(text)
            index._docs.append(tokens)
            freq = Counter(tokens)
            index._freqs.append(freq)
            index._df.update(freq.keys())
        lengths = [len(d) for d in index._docs]
        index._avgdl = (sum(lengths) / len(lengths)) if lengths else 0.0
        return index

    def __len__(self) -> int:
        return len(self._docs)

    def _idf(self, term: str) -> float:
        n = len(self._docs)
        df = self._df.get(term, 0)
        # +1 отвътре — idf никога не става отрицателен за чести термини
        return math.log(1.0 + (n - df + 0.5) / (df + 0.5))

    def scores(self, query: str) -> list[float]:
        """BM25 оценка на всеки документ спрямо заявката."""
        terms = tokenize(query)
        out = [0.0] * len(self._docs)
        if not terms or not self._docs:
            return out

        idf = {t: self._idf(t) for t in set(terms)}
        for i, freq in enumerate(self._freqs):
            length = len(self._docs[i])
            norm = self.k1 * (1 - self.b + self.b * (length / self._avgdl if self._avgdl else 1.0))
            total = 0.0
            for term in terms:
                f = freq.get(term)
                if not f:
                    continue
                total += idf[term] * (f * (self.k1 + 1)) / (f + norm)
            out[i] = total
        return out

    def top_n(self, query: str, n: int) -> list[tuple[int, float]]:
        """[(индекс на документ, оценка)] — само с оценка > 0, най-добрите първи."""
        scored = [(i, s) for i, s in enumerate(self.scores(query)) if s > 0]
        scored.sort(key=lambda pair: pair[1], reverse=True)
        return scored[:n]


def reciprocal_rank_fusion(
    rankings: list[list[str]], k: int = 60
) -> dict[str, float]:
    """RRF: слива класирания по РАНГ, не по оценка.

    Косинусовото сходство и BM25 са в несравними скали — нормализирането им
    една спрямо друга е произволно. RRF ползва само позицията: документ на
    ранг r получава 1/(k+r) от всяко класиране, в което се среща.

    Args:
        rankings: списък от класирания; всяко е списък от id-та, най-добрият пръв
        k: изглаждащ параметър (60 е стандартната стойност)

    Returns:
        {id: сумарна RRF оценка}
    """
    fused: dict[str, float] = {}
    for ranking in rankings:
        for rank, doc_id in enumerate(ranking, start=1):
            fused[doc_id] = fused.get(doc_id, 0.0) + 1.0 / (k + rank)
    return fused
