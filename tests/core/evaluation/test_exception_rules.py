import ast
import unittest

from src.core.evaluation import exception_rules
from src.core.evaluation.exception_rules import (
    evaluate_exception_ast,
    split_exception_tokens,
    validate_exception_expression,
    validate_exception_token,
)
from src.core.exceptions import DomainValueError, ErrorCode, VideoScriptsError
from src.core.models import VideoProps

_SAMPLE_VID = VideoProps(
    filename="가나다_10_고화질.mp4",
    width=1920,
    height=1080,
    rotate_type=0,
    fps=60.0,
    vid_kbps=9500,
    aud_kbps=192,
    vid_size_MB=120.0,
    duration=100.0,
    codec="h264",
    keyframe_interval=1.0,
)


class TestExceptionRulesModule(unittest.TestCase):
    """AST 화이트리스트 기반 예외 조건식 파싱, 검증 및 토큰 분리 유틸리티를 검증"""

    def _assert_error_contains(self, cases: dict[str, str]) -> None:
        for expr, expected in cases.items():
            with self.subTest(expr=expr):
                fn, err = validate_exception_token(expr)
                self.assertIsNone(fn)
                assert err is not None
                self.assertIn(expected, err)

    def test_split_exception_tokens_delimiters_and_whitespace(self) -> None:
        """쉼표, 세미콜론 구분자 및 공백, 빈 토큰 정리를 검증"""
        self.assertEqual(
            split_exception_tokens(" sample ; v.fps >= 60, , RAW "),
            ["sample", "v.fps >= 60", "RAW"],
        )

    def test_exception_ast_security_and_safe_evaluation(self) -> None:
        """예외 규칙 파서가 AST 화이트리스트로 안전 식을 평가하고 위험한 속성/호출/연산을 차단하는지 검증"""
        safe_cases = [
            ("v.duration < 150", True),
            ("10 <= v.duration <= 200", True),
            ("v.codec in ('h264', 'hevc')", True),
            ("v.filename.lower().endswith('.mp4')", True),
            ("round(v.aspect_ratio, 1) >= 1.7", True),
            ("lambda p: p.fps >= 29 and len(p.filename) > 3", True),
            ("v.filename[:3] == 'vid'", False),
            ("lambda_clip", False),
        ]
        for expr, expected in safe_cases:
            fn, err = validate_exception_token(expr)
            self.assertIsNone(err, f"Unexpected error for {expr}: {err}")
            assert fn is not None
            self.assertEqual(fn(_SAMPLE_VID), expected, f"Mismatch for {expr}")

        blocked_cases = [
            "v.__class__",
            "lambda v: ().__class__.__bases__[0].__subclasses__()",
            "lambda v: __import__('os')",
            "lambda v: eval('1')",
            "lambda v: [x for x in range(10)]",
            "v.duration < 9**99",
            "len(v.filename * 100000) > 0",
            "v.nonexistent_field == 1",
            "lambda: True",
            "lambda a, b: a == b",
        ]
        for bad_expr in blocked_cases:
            fn_bad, err_bad = validate_exception_token(bad_expr)
            self.assertIsNone(fn_bad, f"Unsafe expression was allowed: {bad_expr}")
            self.assertIsNotNone(err_bad)

        # 동적 체이닝 반복(예: (v.filename * 100) * 100) 런타임 상한 차단 검증
        fn_chain, err_chain = validate_exception_token("len((v.filename * 100) * 100) > 0")
        assert fn_chain is not None
        self.assertIsNone(err_chain)
        self.assertFalse(fn_chain(_SAMPLE_VID))

    def _assert_evaluates(self, cases: list[tuple[str, bool]]) -> None:
        for expr, expected in cases:
            with self.subTest(expr=expr):
                fn, err = validate_exception_token(expr)
                self.assertIsNone(err)
                assert fn is not None
                self.assertEqual(fn(_SAMPLE_VID), expected)

    def _assert_rejected(self, exprs: list[str]) -> None:
        for expr in exprs:
            with self.subTest(expr=expr):
                fn, err = validate_exception_token(expr)
                self.assertIsNone(fn)
                self.assertIsNotNone(err)

    def test_boolean_operators_follow_truth_table(self) -> None:
        """and/or 조합이 피연산자별 진리표대로 평가되는지 검증"""
        self._assert_evaluates(
            [
                ("v.fps == 60 and v.width == 1920", True),
                ("v.fps == 60 and v.width == 0", False),
                ("v.fps == 0 and v.width == 1920", False),
                ("v.fps == 0 or v.width == 1920", True),
                ("v.fps == 60 or v.width == 0", True),
                ("v.fps == 0 or v.width == 0", False),
                ("not v.fps == 0", True),
                ("-v.fps < 0", True),
                ("v.keyframe_interval is None", False),
                ("v.codec not in ('hevc', 'av1')", True),
                ("v.codec not in ('h264',)", False),
            ]
        )

    def test_slices_and_nested_calls_evaluate(self) -> None:
        """슬라이스의 하한, 상한, 간격 생략 조합과 문자열 메서드 호출을 검증"""
        self._assert_evaluates(
            [
                ("v.codec[1:] == '264'", True),
                ("v.codec[:2] == 'h2'", True),
                ("v.codec[1:3] == '26'", True),
                ("v.codec[::2] == 'h6'", True),
                ("v.codec.upper() == 'H264'", True),
            ]
        )

    def test_pow_limits_apply_statically_and_at_runtime(self) -> None:
        """거듭제곱 밑, 지수 상한이 경계값 포함 허용, 초과 차단으로 정적, 실행 시점 모두 적용되는지 검증"""
        self._assert_evaluates(
            [
                ("lambda v: 2 ** 20 > 0", True),
                ("lambda v: 10000000 ** 2 > 0", True),
                ("v.width ** 20 > 0", True),
                ("(v.width * 5000) ** 2 > 0", True),
                ("1.5 ** (v.fps / 3) > 0", True),
                ("1.5 ** (v.fps / 2) > 0", False),
                ("(v.width * 10000) ** 2 > 0", False),
            ]
        )
        self._assert_rejected(
            [
                "lambda v: 2 ** 21 > 0",
                "lambda v: 2 ** -21 > 0",
                "lambda v: 10000001 ** 2 > 0",
                "v.width ** 21 > 0",
                "lambda v: v.width << 2",
                "lambda v: v.width @ 2",
            ]
        )

    def test_sequence_repeat_limits(self) -> None:
        """시퀀스 반복 상한이 경계값 포함 허용, 초과 차단이며 비시퀀스 곱은 막지 않는지 검증"""
        self._assert_evaluates(
            [
                ("lambda v: len('a' * 1000) == 1000", True),
                ("lambda v: len(1000 * 'a') == 1000", True),
                ("v.codec * 250 == v.codec * 250", True),
                ("v.codec * 251 == v.codec * 251", False),
                ("v.width * 1001 > 0", True),
                ("len(v.filename) * 1001 > 0", True),
            ]
        )
        self._assert_rejected(
            [
                "lambda v: len('a' * 1001) > 0",
                "lambda v: len(1001 * 'a') > 0",
                "lambda v: len('a' * -1001) > 0",
                "lambda v: len((1, 2) * 1001) > 0",
                "v.codec * 1001 == ''",
                "v.filename * 1001 == ''",
                "v.filename.lower() * 1001 == ''",
            ]
        )

    def test_nesting_depth_limit(self) -> None:
        """조건식 중첩 깊이가 상한(32)까지 허용되고 초과 시 차단되는지 검증"""
        nested = lambda n: "abs(" * n + "v.fps" + ")" * n  # noqa: E731
        self._assert_evaluates([(nested(31), True)])
        self._assert_rejected([nested(32)])

    def test_syntax_whitelist_rejections(self) -> None:
        """허용되지 않은 속성, 호출 형태, 리터럴 타입이 검증 단계에서 차단되는지 검증"""
        self._assert_rejected(
            [
                "v.codec.title == 'x'",
                "v.filename.format('x') == ''",
                "v.filename.__len__() > 0",
                "round(v.fps, ndigits=1) > 0",
                "max(*[1, 2]) > v.fps",
                "b'x' == v.codec",
                "1j > v.fps",
            ]
        )

    def test_ast_node_handlers_accept_known_forms(self) -> None:
        """AST 노드 종류별 허용 예제가 검증을 통과하고 기존과 같은 값으로 평가되는지 고정"""
        self._assert_evaluates(
            [
                ("lambda v: 1 == 1", True),  # Constant
                ("lambda v: v == v", True),  # Name
                ("v.fps == 60", True),  # Attribute
                ("len(v.filename) > 3", True),  # Call
                ("v.codec[0] == 'h'", True),  # Subscript
                ("v.codec[1:] == '264'", True),  # Slice
                ("v.fps == 60 and v.width == 1920", True),  # BoolOp
                ("not v.fps == 0", True),  # UnaryOp
                ("v.fps / 2 == 30", True),  # BinOp
                ("10 <= v.duration <= 200", True),  # Compare
                ("lambda v: 1 if v.fps > 0 else 2", True),  # IfExp
                ("v.codec in ('h264', 'hevc')", True),  # Tuple
                ("lambda v: len([1, 2]) == 2", True),  # List
                ("lambda v: 1 in {1, 2}", True),  # Set
            ]
        )

    def test_ast_node_handlers_reject_disallowed_forms(self) -> None:
        """AST 노드 종류별 거부 예제가 검증 단계에서 기존과 같이 차단되는지 고정"""
        self._assert_rejected(
            [
                "b'x' == v.codec",  # Constant
                "lambda v: w > 0",  # Name
                "v.__class__",  # Attribute
                "lambda v: eval('1')",  # Call
                "lambda v: [1, 2][v.__class__] == 1",  # Subscript
                "v.codec[v.__class__:] == ''",  # Slice
                "v.fps == 60 and v.__class__",  # BoolOp
                "v.codec == v.__class__",  # Compare
                "lambda v: 1 if v.__class__ else 2",  # IfExp
                "lambda v: (v.__class__,) == (1,)",  # Tuple
                "lambda v: [v.__class__] == []",  # List
                "lambda v: {v.__class__} == {1}",  # Set
            ]
        )

    def test_ast_node_handlers_block_failing_runtime_forms(self) -> None:
        """검증을 통과해도 실행 시 예외가 나는 예제가 판정 False로 유지되는지 고정"""
        self._assert_evaluates(
            [
                ("v.width[0] == 1", False),  # Subscript 인덱싱 대상 타입
                ("v.codec[1:2:0] == ''", False),  # Slice 간격 0
                ("-v.filename > 0", False),  # UnaryOp 피연산자 타입
            ]
        )

    def test_rejection_messages_keep_security_wording(self) -> None:
        """보안 경계 오류 메시지가 노드 종류별로 기존 문구를 유지하는지 고정"""
        self._assert_error_contains(
            {
                "v.__class__": "내부 속성 접근은 허용되지 않습니다: '__class__'",
                "v.nonexistent_field == 1": "존재하지 않거나 허용되지 않은 비디오 속성입니다: 'nonexistent_field'",
                "v.codec.title == 'x'": "허용되지 않은 속성 접근입니다: 'title'",
                "lambda v: eval('1')": "허용되지 않은 함수 호출입니다: 'eval'",
                "v.filename.format('x') == ''": "허용되지 않은 메서드 호출입니다: 'format'",
                "v.width << 2": "허용되지 않은 이항 연산자입니다: LShift",
                "lambda v: [x for x in v.filename]": "허용되지 않은 문법 요소입니다: ListComp",
            }
        )

    def test_validation_error_codes(self) -> None:
        """검증 단계 오류가 공개 ErrorCode 값을 유지하는지 고정"""
        cases: list[tuple[str, ErrorCode]] = [
            ("v.__class__", ErrorCode.RULE_ATTR_ACCESS_DENIED),
            ("v.nonexistent_field == 1", ErrorCode.RULE_ATTR_ACCESS_DENIED),
            ("v.codec.title == 'x'", ErrorCode.RULE_ATTR_ACCESS_DENIED),
            ("eval('1')", ErrorCode.RULE_CALL_DENIED),
            ("v.filename.format('x') == ''", ErrorCode.RULE_CALL_DENIED),
            ("v.width << 2", ErrorCode.RULE_SYNTAX_UNSUPPORTED),
            ("[x for x in v.filename]", ErrorCode.RULE_SYNTAX_UNSUPPORTED),
            ("v.duration < 9**99", ErrorCode.RULE_POWER_RANGE),
            ("len(v.filename * 100000) > 0", ErrorCode.RULE_SEQ_REPEAT_LIMIT),
            ("abs(" * 32 + "v.fps" + ")" * 32, ErrorCode.RULE_NESTING_EXCEEDED),
        ]
        for expr, expected in cases:
            with self.subTest(expr=expr):
                with self.assertRaises(DomainValueError) as ctx:
                    validate_exception_expression(expr, param_name="v")
                self.assertEqual(ctx.exception.code, expected)

    def test_lambda_format_error_code(self) -> None:
        """람다 형식 검증 오류가 공개 ErrorCode 값을 유지하는지 고정"""
        expr = "(lambda v: v.fps > 0)"
        with self.assertRaises(DomainValueError) as ctx:
            validate_exception_expression(expr)
        self.assertEqual(ctx.exception.code, ErrorCode.RULE_LAMBDA_FORMAT)
        self.assertIn("람다 식은 'lambda v: ...' 형태로 입력해야 합니다.", str(ctx.exception))

        fn, err = validate_exception_token(expr)
        self.assertIsNone(fn)
        assert err is not None
        self.assertIn("람다 식은 'lambda v: ...' 형태로 입력해야 합니다.", err)

    def test_evaluation_error_codes(self) -> None:
        """평가 단계 오류가 공개 ErrorCode 값을 유지하는지 고정"""
        cases: list[tuple[str, ErrorCode]] = [
            ("v.codec.title", ErrorCode.RULE_ATTR_ACCESS_DENIED),
            ("v.filename.format('x')", ErrorCode.RULE_CALL_DENIED),
            ("v.codec ** 2", ErrorCode.RULE_POWER_TYPE),
            ("v.width ** 21", ErrorCode.RULE_POWER_RANGE),
            ("v.filename * 1001", ErrorCode.RULE_SEQ_REPEAT_LIMIT),
            ("v.width[0]", ErrorCode.RULE_INDEX_TYPE),
            ("f'{v.fps}'", ErrorCode.RULE_SYNTAX_UNSUPPORTED),
        ]
        for expr, expected in cases:
            with self.subTest(expr=expr):
                node = ast.parse(expr, mode="eval").body
                with self.assertRaises(VideoScriptsError) as ctx:
                    _ = evaluate_exception_ast(node, {"v": _SAMPLE_VID})
                self.assertEqual(ctx.exception.code, expected)

    def test_ast_handler_tables_are_paired(self) -> None:
        """검증, 평가 AST 핸들러 표가 같은 노드 키를 갖고 모든 핸들러가 호출 가능한지 고정"""
        validator_table = exception_rules._AST_VALIDATORS
        evaluator_table = exception_rules._AST_EVALUATORS
        self.assertEqual(set(validator_table), set(evaluator_table))
        representative_cases: dict[type[ast.AST], str] = {
            ast.Constant: "lambda v: 1 == 1",
            ast.Name: "lambda v: v == v",
            ast.Attribute: "v.fps == 60",
            ast.Call: "len(v.filename) > 3",
            ast.Subscript: "v.codec[0] == 'h'",
            ast.Slice: "v.codec[1:] == '264'",
            ast.BoolOp: "v.fps == 60 and v.width == 1920",
            ast.UnaryOp: "not v.fps == 0",
            ast.BinOp: "v.fps / 2 == 30",
            ast.Compare: "10 <= v.duration <= 200",
            ast.IfExp: "lambda v: 1 if v.fps > 0 else 2",
            ast.Tuple: "v.codec in ('h264', 'hevc')",
            ast.List: "lambda v: len([1, 2]) == 2",
            ast.Set: "lambda v: 1 in {1, 2}",
        }
        self.assertEqual(set(representative_cases), set(validator_table))
        for node_type, expr in representative_cases.items():
            with self.subTest(node_type=node_type.__name__, expr=expr):
                self.assertTrue(callable(validator_table.get(node_type)))
                self.assertTrue(callable(evaluator_table.get(node_type)))
                fn, err = validate_exception_token(expr)
                self.assertIsNone(err)
                assert fn is not None
                self.assertTrue(fn(_SAMPLE_VID))

    def test_video_props_derived_attribute_lookup(self) -> None:
        """VideoProps 파생 속성 조회가 허용 속성은 값을 돌려주고 그 밖은 판정 False로 차단하는지 고정"""
        self._assert_evaluates(
            [
                ("v.aspect_ratio >= 1.7", True),
                ("lambda v: v.codec.lower", False),
            ]
        )
        self._assert_error_contains(
            {"v.nonexistent_field == 1": "존재하지 않거나 허용되지 않은 비디오 속성입니다"}
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
