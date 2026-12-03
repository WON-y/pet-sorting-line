"""손 3 분석 기록 정리 도구 시험 (code/tools/hand3_log.py)."""

import importlib.util
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "hand3_log", Path(__file__).resolve().parents[1] / "code" / "tools" / "hand3_log.py"
)
hand3_log = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(hand3_log)

# MY_DATA.HTM 흉내: 빈 틀 머리줄, 다른 프로그램(T7) 기록, 빈 플래시(0xFF)가 섞여 있다
SAMPLE = (
    b"<html>Time (seconds),test,src,ev,raw,id,conf,n,mm,mode,dng,why\n"
    b"1.0,T7,F,1,1,1,83,frame,3,12\n"
    b"0.5,H3,F,boot,-1,-1,0,0,0,2,0,\n"
    b"10.0,H3,F,f,1,1,85,0,600,2,0,\n"
    b"10.1,H3,F,up,-1,-1,0,0,600,2,0,to1\n"
    b"13.1,H3,F,count,-1,-1,0,0,600,2,0,pct92\n"
    b"16.1,H3,F,mode,-1,-1,0,0,600,1,0,up1\n"
    b"20.0,H3,F,f,2,2,81,98,600,1,0,\n"
    b"20.5,H3,F,mode,-1,-1,0,0,600,2,0,cam2\n"
    b"21.0,H3,F,f,3,3,77,6,600,2,0,\n"
    b"22.0,H3,F,mode,-1,-1,0,0,600,3,0,cam3\n"
    b"23.0,H3,F,f,4,0,90,10,600,3,0,\n"
    b"30.0,H3,F,dng,-1,-1,0,0,150,3,2,mm150\n"
    b"\xff\xff\xff"
)


def test_parse_keeps_only_h3_rows():
    rows = hand3_log.parse(SAMPLE)
    assert rows and all(r["test"] == "H3" for r in rows)
    assert rows[0]["ev"] == "boot" and rows[0]["session"] == 1
    assert [r["why"] for r in rows if r["ev"] == "mode"] == ["up1", "cam2", "cam3"]


def test_frame_runs_take_length_from_next_row():
    runs = hand3_log.frame_runs(hand3_log.parse(SAMPLE))
    assert [(r["raw"], r["len"]) for r in runs] == [(1, 98), (2, 6), (3, 10), (4, None)]


def test_report_names_causes_and_hints():
    text = hand3_log.report(hand3_log.parse(SAMPLE))
    assert "카메라가 주먹으로 읽음" in text
    assert "카메라가 손바닥으로 읽음" in text
    assert "주먹 81%×6" in text  # 주먹으로 바뀌기 직전 카메라 읽기
    assert "150mm" in text
    assert "ID 4(빈 배경)" in text


def test_sessions_split_on_boot():
    two = SAMPLE + b"\n0.4,H3,F,boot,-1,-1,0,0,0,2,0,\n5.0,H3,F,mode,-1,-1,0,0,90,2,2,sonar\n"
    rows = hand3_log.parse(two)
    assert rows[-1]["session"] == 2
    assert "초음파 정지 거리" in hand3_log.report(rows)


def test_face_unlock_and_noauth():
    # 2026-12-03: 점검 잠금 해제 = 손 4 관리자 얼굴(auth) + OK 2초 → 일시 정지 (why face)
    face = SAMPLE + (
        b"\n0.4,H3,F,boot,-1,-1,0,0,0,2,0,\n"
        b"1.0,H3,F,mode,-1,-1,0,0,600,3,0,cam3\n"
        b"3.0,H3,F,rej,-1,-1,0,0,600,3,0,noauth\n"
        b"5.0,H3,F,auth,-1,-1,0,0,600,3,0,face\n"
        b"5.5,H3,F,up,-1,-1,0,0,600,3,0,unlock\n"
        b"7.5,H3,F,mode,-1,-1,0,0,600,2,0,face\n"
    )
    text = hand3_log.report(hand3_log.parse(face))
    assert "관리자 얼굴 + OK 2초 잠금 해제" in text
    assert "관리자 얼굴 확인 없이 잠금 해제 시도" in text
    assert "얼굴 확인 받음 1번" in text


def test_empty_input():
    assert "H3 기록이 없습니다" in hand3_log.report(hand3_log.parse(b"nothing"))
