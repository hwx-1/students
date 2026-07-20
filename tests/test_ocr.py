import pytest

from syu_electives.errors import CaptchaError
from syu_electives.ocr import CaptchaSolver


class FakeEngine:
    def __init__(self, result):
        self.result = result

    def classification(self, _image):
        return self.result


def solver_with_result(result):
    solver = CaptchaSolver.__new__(CaptchaSolver)
    solver._engine = FakeEngine(result)
    return solver


def test_solver_accepts_login_length_and_strips_noise():
    assert solver_with_result(" ng2j\n").solve(b"image") == "ng2j"


def test_solver_accepts_five_character_selection_captcha():
    assert solver_with_result("sxbq3").solve(b"image", expected_lengths=(5, 4)) == "sxbq3"


def test_solver_rejects_unexpected_length():
    with pytest.raises(CaptchaError, match="不是 4"):
        solver_with_result("abcde").solve(b"image")
