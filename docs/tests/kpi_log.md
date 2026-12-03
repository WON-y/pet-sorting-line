# KPI 시험 기록

시험할 때마다 한 줄씩 추가한다. 실패하면 원인과 고친 내용을 비고에 적는다. 정의: `docs/PRD.md` 4절.
측정 방법·횟수·합격 기준: [`measurement_plan.md`](measurement_plan.md). 판정 KPI 집계: `py tools/kpi_report.py --since … --until … --name "조건"`.

| 날짜 | KPI | 조건 (조명·거리·버전) | 시도 | 성공 | 결과값 | 측정자 | 비고 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 2026-11-18 | N10 | v0, 온라인+휴대폰 val 334장 | 334 | 328 | 98.2%, clear_nolabel 86.4% | 이채원 | 벨트 데이터 아님 |
