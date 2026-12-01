# 가설 B SFT 단계 (데이터·학습·평가)

교사 모델 풀이(MMFineReason)로 Qwen3-VL-4B-Instruct를 SFT한 단계다. 원래 `assignment/experiments/hypB_data`, `hypB_train`, `hypB_eval`에 있던 것을 내용 그대로 옮겼다.

| 폴더 | 내용 | 담당 (GitHub) |
|---|---|---|
| [`data/`](data/README.md) | SFT 데이터 구성(분야 배정, 필터, 오염 검사, 목록) | codezerodone |
| [`train/jinho/`](train/jinho/README.md) | SFT 학습 | OnlyDev321 |
| [`train/yoonseok/`](train/yoonseok/README.md) | SFT 학습(E1·E2) | codezerodone |
| [`eval/jinho/`](eval/jinho/README.md) | SFT 평가·분석 | OnlyDev321 |
| [`eval/yoonseok/`](eval/yoonseok/README.md) | SFT 평가(E1·E2) | codezerodone |

다음 단계(자기 응답 DPO)는 [`experiments/hypB-train/`](../hypB-train/README.md)에 있다.
