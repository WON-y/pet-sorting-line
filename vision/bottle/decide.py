"""프레임 판정 결과로 판정 코드를 정한다 (docs/spec/modes_and_states.md 4절).

벨트를 멈추지 않고 찍으면 사진 한 장은 흔들림(모션 블러)에 약하다. 그래서 병이 판정 구역 안에 있는 동안
여러 장(`vision.frames`)을 찍고, 흐린 장을 뺀 뒤(`vision.sharp_keep`), 남은 장을 합쳐(`vision.vote`) 판정한다.

- `vote: mean` (기본): 확률 평균. 색 모델·라벨 모델은 2클래스라 top1 신뢰도로 확률을 그대로 되살릴 수 있다
  (P(clear) = clear면 conf, 아니면 1 − conf). 두 모델 확률을 각각 평균한 뒤 `combine`으로 4클래스를 만든다.
  4클래스 모델 하나(single)일 때는 클래스별 신뢰도 합 ÷ 장 수.
- `vote: all`: 예전 방식. 모든 장의 클래스가 같고 모두 신뢰도 기준 이상이어야 확정.
"""
from __future__ import annotations

from collections import Counter

from common.protocol import CLASS_TO_CODE, RECHECK

from .classifier import combine

# 한 장의 결과: (4클래스, 신뢰도, 세부). 세부는 split 모델이면 color·color_conf·label·label_conf
FrameResult = tuple[str, float, dict]


def decide(preds: list[tuple[str, float]], frames: int = 1, conf_threshold: float = 0.6) -> tuple[str, str]:
    """`vote: all` 규칙. preds: [(클래스, 신뢰도), ...] 최근 프레임.

    반환: (대표 클래스, 판정 코드). 프레임 없음·부족·불일치·신뢰도 미달이면 코드 'RE'.
    """
    if len(preds) < frames:
        return (preds[0][0] if preds else "", RECHECK)
    recent = preds[-frames:]
    top, count = Counter(c for c, _ in recent).most_common(1)[0]
    if count == frames and min(conf for _, conf in recent) >= conf_threshold and top in CLASS_TO_CODE:
        return top, CLASS_TO_CODE[top]
    return top, RECHECK


def _is_split(detail: dict) -> bool:
    return all(k in detail for k in ("color", "color_conf", "label", "label_conf"))


def mean_vote(results: list[FrameResult]) -> tuple[str, float, dict]:
    """여러 장의 결과를 확률 평균으로 합친다. 반환: (4클래스, 판정 신뢰도, 세부)."""
    if all(_is_split(d) for _, _, d in results):
        n = len(results)
        p_clear = sum(d["color_conf"] if d["color"] == "clear" else 1 - d["color_conf"] for _, _, d in results) / n
        p_label = sum(d["label_conf"] if d["label"] == "label" else 1 - d["label_conf"] for _, _, d in results) / n
        color, cc = ("clear", p_clear) if p_clear >= 0.5 else ("color", 1 - p_clear)
        label, lc = ("label", p_label) if p_label >= 0.5 else ("nolabel", 1 - p_label)
        cls, conf = combine(color, cc, label, lc)
        return cls, conf, {"color": color, "color_conf": round(cc, 3), "label": label, "label_conf": round(lc, 3)}
    score: dict[str, float] = {}
    for cls, conf, _ in results:
        score[cls] = score.get(cls, 0.0) + conf
    top = max(score, key=score.get)
    return top, score[top] / len(results), {}


def select_sharp(results: list[FrameResult], sharp: list[float], keep: float) -> list[int]:
    """흐린 장을 뺀다: 가장 선명한 장의 `keep` 배 이상인 장의 번호. keep ≤ 0이면 모두 남긴다."""
    if not results:
        return []
    if keep <= 0 or not sharp or max(sharp) <= 0:
        return list(range(len(results)))
    best = max(sharp)
    return [i for i, s in enumerate(sharp) if s >= keep * best]


def aggregate(results: list[FrameResult], sharp: list[float] | None = None, conf_threshold: float = 0.6,
              vote: str = "mean", keep: float = 0.0) -> tuple[str, str, float, dict]:
    """여러 장 → (4클래스, 판정 코드, 판정 신뢰도, 세부).

    결과가 없으면 ("", RE, 0, {}). 신뢰도가 기준 미만이면 코드 RE.
    세부에는 합친 결과(모델별)와 쓴 장 번호(`used`)를 넣는다.
    """
    if not results:
        return "", RECHECK, 0.0, {}
    used = select_sharp(results, sharp or [], keep)
    picked = [results[i] for i in used]
    if vote == "all":
        cls, code = decide([(c, f) for c, f, _ in picked], len(picked), conf_threshold)
        conf = min(f for _, f, _ in picked)
        return cls, code, conf, {"used": used}
    cls, conf, detail = mean_vote(picked)
    code = CLASS_TO_CODE[cls] if conf >= conf_threshold and cls in CLASS_TO_CODE else RECHECK
    return cls, code, conf, detail | {"used": used}
