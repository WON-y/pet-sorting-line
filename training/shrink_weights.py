"""timm 체크포인트(.pt)를 반정밀도(fp16)로 줄여 저장한다. 크기가 절반쯤으로 줄어 GitHub 100MB 한도 아래로 내려간다.

사용:  py training/shrink_weights.py 입력.pt 출력.pt
예)    py training/shrink_weights.py label_convnextv2_t.pt training/weights/label_best.pt

판정 코드(vision/bottle/classifier.py)는 불러올 때 다시 fp32로 바꿔서 쓰므로 정확도 차이는 거의 없다.
Ultralytics YOLO 가중치는 이미 작아서 이 스크립트가 필요 없다.
"""
import os
import sys

import torch


def mb(path: str) -> float:
    return os.path.getsize(path) / 1e6


def main(src: str, dst: str) -> None:
    ck = torch.load(src, map_location="cpu", weights_only=False)
    if not (isinstance(ck, dict) and "timm" in ck and "state" in ck):
        sys.exit("timm 체크포인트가 아니에요 (model_compare_timm.ipynb가 저장한 .pt인지 확인)")
    ck["state"] = {k: (v.half() if v.is_floating_point() else v) for k, v in ck["state"].items()}
    os.makedirs(os.path.dirname(os.path.abspath(dst)), exist_ok=True)
    torch.save(ck, dst)
    print(f"{ck['timm']}  {mb(src):.1f}MB → {mb(dst):.1f}MB  저장: {dst}")
    if mb(dst) > 95:
        print("⚠️ 아직 95MB를 넘어요. GitHub에 올리지 말고 드라이브로 공유하세요.")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2])
