"""인코딩 완료 시각 예측을 기록 패킷으로 재생해 채점하는 수동 스크립트

- 입력: 배치 계획과 사건만 든 정제 패킷 JSON 경로(저장소 밖 자료, 커밋하지 않음)
- 사건 재생과 채점 도우미는 scripts/replay_encode_eta_replay.py, 분석 절차는
  scripts/replay_encode_eta_analysis.py에 있음
- 78은 fps가 없어 대체 fps를 씀. 채점 시각은 일시중지를 뺀 배치 경과 초로 맞춤
- `--fps-from-batch`는 채점 진단용으로 81의 같은 id fps를 78에 채움. 실제 실행에는 없음

사용 예:
    python scripts/replay_encode_eta.py <패킷.json> --baseline-speed-factor 8
    python scripts/replay_encode_eta.py <패킷.json> --baseline-speed-factor 10 --batch 81 --verbose
    python scripts/replay_encode_eta.py <패킷.json> --work-model old --batch 81
    python scripts/replay_encode_eta.py <패킷.json> --batch 78 --fps-from-batch 81
    python scripts/replay_encode_eta.py <패킷.json> --fit
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.replay_encode_eta_analysis import run_analysis, run_fit
from scripts.replay_encode_eta_replay import (
    FPS_FALLBACK_DEFAULT,
    batch_metrics,
    batch_speed_factor,
    fill_fps_from_batch,
    normalise_packet,
    print_batch,
    replay_batch,
)


def main() -> int:
    """패킷을 재생해 배치별 채점 결과를 출력"""
    parser = argparse.ArgumentParser(description="인코딩 완료 시각 예측을 기록 패킷으로 재생해 채점")
    parser.add_argument("packet", help="정제 패킷 JSON 경로(저장소 밖)")
    parser.add_argument(
        "--baseline-speed-factor",
        type=float,
        default=None,
        help="기준 배속(1080p 30fps). 생략하면 배치 시작 줄의 speed_factor, 없으면 8.0",
    )
    parser.add_argument("--fps-fallback", type=float, default=FPS_FALLBACK_DEFAULT, help="fps를 모르는 항목의 대체 fps")
    parser.add_argument("--batch", default="all", help="all, 78, 81처럼 배치 번호 선택")
    parser.add_argument("--work-model", choices=("old", "new"), default="new", help="작업량 식 선택(기본 new)")
    parser.add_argument("--fit", action="store_true", help="fps를 아는 배치에서 프레임 비용 계수를 맞춰 출력")
    parser.add_argument(
        "--fps-from-batch",
        default=None,
        help=(
            "fps를 아는 배치(예: 81)의 같은 id fps를 fps가 없는 배치(78) 항목에 채움. "
            "채점 전용 진단이며 실제 실행에는 이 정보가 없음"
        ),
    )
    parser.add_argument("--cutoff", type=float, default=None, help="이 배치 경과 초까지만 사건을 전달(미래 누출 점검)")
    parser.add_argument("--verbose", action="store_true", help="시각별 값을 모두 출력")
    parser.add_argument(
        "--perturb",
        action="store_true",
        help="가중치 x0.5/x2, 합성 프로파일, 기준, 동시 실행 슬롯 계수를 흔들어 화면 기준선과 비교",
    )
    parser.add_argument(
        "--loo",
        action="store_true",
        help="파일 하나를 빼고 그 속도를 예측해 기기 공통 속도와 빌린 중앙값을 비교",
    )
    parser.add_argument(
        "--synthetic-machines",
        action="store_true",
        help="여러 계수 표의 합성 기기에서 세 슬롯 배치를 40 시드로 돌려 예측 오차를 냄",
    )
    parser.add_argument(
        "--matrix",
        action="store_true",
        help="perturb, loo, synthetic-machines를 모두 돌리고 통과/실패 조건을 요약",
    )
    args = parser.parse_args()
    if args.fit:
        return run_fit(args.packet, args.fps_fallback)
    batches = normalise_packet(args.packet)
    if args.perturb or args.loo or args.synthetic_machines or args.matrix:
        return run_analysis(args, batches)
    if args.fps_from_batch is not None:
        filled = fill_fps_from_batch(batches, str(args.fps_from_batch))
        if filled:
            for batch_id, item_id, fps in filled:
                print(f"fps from batch {args.fps_from_batch}: batch {batch_id} id {item_id} -> {fps:.3f}")
        else:
            print(f"fps from batch {args.fps_from_batch}: 채울 항목 없음")
    for batch, packed in batches:
        if args.batch != "all" and str(batch["batch"]) != str(args.batch):
            continue
        baseline = args.baseline_speed_factor
        if baseline is None:
            baseline = batch_speed_factor(packed)
        rows, end_sec, slots, solo_sec = replay_batch(
            batch, packed, baseline, args.fps_fallback, args.cutoff, args.work_model
        )
        if end_sec is None:
            print(
                f"batch {batch['batch']}: no batch end event (log cut mid-batch), "
                "excluded from accuracy totals"
            )
            continue
        print_batch(
            batch["batch"], end_sec, slots, rows, batch_metrics(rows, end_sec, solo_sec), args.verbose
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
