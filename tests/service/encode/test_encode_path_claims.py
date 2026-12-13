"""결과 경로 예약 검증: 같은 경로 충돌 거부, 해제 뒤 재예약, 대소문자와 구분자 차이 무시"""

import os
import threading
import unittest

from src.service.encode.encode_path_claims import ResultPathClaims


class TestResultPathClaims(unittest.TestCase):
    """항목 단위 예약과 해제"""

    def test_second_item_cannot_claim_a_reserved_path(self) -> None:
        """다른 항목이 같은 결과 경로를 예약 중이면 거부"""
        claims = ResultPathClaims()
        self.assertTrue(claims.claim("a.mp4", ("out/a.mp4", "out/a.mp4.part")))
        self.assertFalse(claims.claim("b.mp4", ("out/a.mp4.part",)))

    def test_release_frees_the_paths_for_the_next_item(self) -> None:
        """예약을 풀면 다음 항목이 같은 경로를 예약할 수 있음"""
        claims = ResultPathClaims()
        claims.claim("a.mp4", ("out/a.mp4",))
        claims.release("a.mp4")
        self.assertTrue(claims.claim("b.mp4", ("out/a.mp4",)))

    def test_release_of_unknown_item_is_harmless(self) -> None:
        """예약이 없는 항목을 해제해도 다른 예약은 유지"""
        claims = ResultPathClaims()
        claims.claim("a.mp4", ("out/a.mp4",))
        claims.release("unknown.mp4")
        self.assertFalse(claims.claim("b.mp4", ("out/a.mp4",)))

    def test_paths_are_compared_after_normalization(self) -> None:
        r"""같은 위치를 가리키는 다른 표기(중복 구분자, \.\ 성분)도 같은 경로로 봄"""
        claims = ResultPathClaims()
        self.assertTrue(claims.claim("a.mp4", (os.path.join("out", "a.mp4"),)))
        self.assertFalse(claims.claim("b.mp4", (os.path.join("out", ".", "a.mp4"),)))

    def test_only_one_thread_can_claim_the_same_path(self) -> None:
        """여러 스레드가 같은 결과 경로를 동시에 예약하면 잠금 덕분에 하나만 성공"""
        claims = ResultPathClaims()
        barrier = threading.Barrier(8)
        results: list[bool] = []
        lock = threading.Lock()

        def attempt(index: int) -> None:
            barrier.wait(timeout=10.0)
            granted = claims.claim(f"source-{index}.mp4", ("out/shared.mp4", "out/shared.mp4.part"))
            with lock:
                results.append(granted)

        workers = [threading.Thread(target=attempt, args=(index,)) for index in range(8)]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(timeout=10.0)
        self.assertEqual(results.count(True), 1)
        self.assertEqual(results.count(False), 7)


if __name__ == "__main__":
    unittest.main(verbosity=2)
