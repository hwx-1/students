from syu_electives.client import QiangzhiClient, generate_encoded
from syu_electives.models import Course, SelectionRound
from syu_electives.monitor import CAPTCHA_TOKENS


def javascript_reference(data_str: str, account: str, password: str) -> str:
    scode, sxh = data_str.split("#", 1)
    code = account + "%%%" + password
    encoded = ""
    index = 0
    while index < len(code):
        if index < 20:
            amount = int(sxh[index])
            encoded += code[index : index + 1] + scode[0:amount]
            scode = scode[amount:]
        else:
            encoded += code[index:]
            index = len(code)
        index += 1
    return encoded


def test_generate_encoded_matches_login_javascript():
    data_str = "Aih855s98YctFcp65Z1g45216h7085On015S5#12221233212321311221"
    expected = javascript_reference(data_str, "20260001", "p@ssword123")
    assert generate_encoded(data_str, "20260001", "p@ssword123") == expected
    assert "20260001%%%p@ssword123" != expected


def test_course_query_values_are_pre_encoded_once_for_requests():
    params = QiangzhiClient._course_query_params(keyword="碳中和", teacher="孙晓雪")
    assert params["kcxx"] == "%E7%A2%B3%E4%B8%AD%E5%92%8C"
    assert params["skls"] == "%E5%AD%99%E6%99%93%E9%9B%AA"
    assert params["sfym"] == "false"
    assert params["sfct"] == "false"
    assert params["sfxx"] == "false"


def test_datatable_body_has_all_expected_columns():
    body = QiangzhiClient._datatable_body(200, 200, 2)
    assert body["iDisplayStart"] == "200"
    assert body["iDisplayLength"] == "200"
    assert body["iColumns"] == "12"
    assert body["mDataProp_8"] == "syrs"


def test_round_parser_uses_full_table_row_name():
    class Response:
        text = """
        <table><tr><td>公共选修课</td><td>开放</td>
        <td><a href="/jsxsd/xsxk/xsxk_index?jx0502zbid=ROUND123">进入选课</a></td>
        </tr></table>
        """

        headers = {"Content-Type": "text/html"}

    client = QiangzhiClient.__new__(QiangzhiClient)
    client._request = lambda *_args, **_kwargs: Response()
    client._ensure_authenticated = lambda _response: None
    rounds = client.list_rounds()
    assert rounds == [
        SelectionRound(
            "ROUND123",
            "公共选修课 开放 进入选课",
            "/jsxsd/xsxk/xsxk_index?jx0502zbid=ROUND123",
        )
    ]


def make_verify_course():
    return Course.from_api(
        {
            "jx0404id": "CLASS-31007005",
            "kch": "31007005",
            "kcmc": "中华优秀传统文化（思政类）",
            "skls": "测试教师",
            "sksj": "星期一 1-2节",
        }
    )


class VerifyResponse:
    status_code = 200
    headers = {"Content-Type": "text/html"}

    def __init__(self, text):
        self.text = text


def make_verify_client(pages):
    client = QiangzhiClient.__new__(QiangzhiClient)
    client._request = lambda _method, path, **_kwargs: VerifyResponse(pages[path])
    client._ensure_authenticated = lambda _response: None
    client._looks_like_login = lambda _response: False
    return client


def test_verify_selected_accepts_result_page_without_literal_selection_word():
    from syu_electives.client import SELECTION_RESULT_PATH, TIMETABLE_PATH

    course = make_verify_course()
    client = make_verify_client(
        {
            SELECTION_RESULT_PATH: "课程编号 31007005 课程名称 中华优秀传统文化（思政类） 测试教师",
            TIMETABLE_PATH: "课程表 暂无数据",
        }
    )
    assert client.verify_selected(course) is True


def test_verify_selected_falls_back_to_timetable():
    from syu_electives.client import SELECTION_RESULT_PATH, TIMETABLE_PATH

    course = make_verify_course()
    client = make_verify_client(
        {
            SELECTION_RESULT_PATH: "选课结果 暂无数据",
            TIMETABLE_PATH: "学生课表 31007005 中华优秀传统文化（思政类）",
        }
    )
    assert client.verify_selected(course) is True


def test_verify_selected_requires_both_sources_to_confirm_absence():
    from syu_electives.client import SELECTION_RESULT_PATH, TIMETABLE_PATH

    course = make_verify_course()
    both_empty = make_verify_client(
        {
            SELECTION_RESULT_PATH: "选课结果 暂无数据",
            TIMETABLE_PATH: "学生课表 暂无数据",
        }
    )
    one_unknown = make_verify_client(
        {
            SELECTION_RESULT_PATH: "正在加载",
            TIMETABLE_PATH: "学生课表 暂无数据",
        }
    )
    assert both_empty.verify_selected(course) is False
    assert one_unknown.verify_selected(course) is None


def test_kaptcha_english_error_is_classified_as_captcha_failure():
    assert "kaptcha.incorrect" in CAPTCHA_TOKENS
