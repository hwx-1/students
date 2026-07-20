from syu_electives.client import QiangzhiClient, generate_encoded
from syu_electives.models import SelectionRound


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
