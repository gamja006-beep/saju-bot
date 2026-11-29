"""새 홈 디자인(templates/index.html + static/home.css + static/app.js) 연결 회귀 테스트.

여기서 쓰는 날짜는 모두 합성(예시) 데이터다. 실제 개인정보가 아니다.
"""

import os
import re
import sys
import unittest
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import saju_bot
import payments


def _read(rel):
    with open(os.path.join(ROOT, rel), "r", encoding="utf-8") as f:
        return f.read()


class HomeServedTest(unittest.TestCase):
    def setUp(self):
        self.c = saju_bot.app.test_client()

    def test_health_still_ok(self):
        r = self.c.get("/health")
        self.assertEqual(r.status_code, 200)
        j = r.get_json()
        self.assertEqual(j["status"], "ok")   # 하위 호환: status 유지
        self.assertIn("revision", j)

    def test_index_and_assets_served(self):
        self.assertEqual(self.c.get("/").status_code, 200)
        for path in ("/static/home.css", "/static/app.css", "/static/app.js"):
            self.assertEqual(self.c.get(path).status_code, 200, path)

    def test_original_home_illustrations_are_local_and_small(self):
        for name in ("hero-night.webp", "basic-report.webp", "deep-report.webp"):
            response = self.c.get("/static/" + name)
            try:
                self.assertEqual(response.status_code, 200, name)
                self.assertEqual(response.data[:4], b"RIFF", name)
                self.assertLess(len(response.data), 150_000, name)
            finally:
                response.close()
        css = _read("static/home.css")
        js = _read("static/app.js")
        self.assertIn("/static/hero-night.webp", css)
        self.assertIn("/static/basic-report.webp", js)
        self.assertIn("/static/deep-report.webp", js)
        self.assertNotIn("sajuin.com", css + js + _read("templates/index.html"))

    def test_index_uses_home_css_only(self):
        html = _read("templates/index.html")
        self.assertIn("/static/home.css", html)
        self.assertNotIn("/static/app.css", html)  # 결제·관리자 화면 공용 CSS 는 홈에서 쓰지 않는다.

    def test_pinch_zoom_allowed_for_older_users(self):
        html = _read("templates/index.html")
        self.assertIn("width=device-width", html)
        self.assertNotIn("maximum-scale", html)
        self.assertNotIn("user-scalable", html)

    def test_customer_pages_use_home_css(self):
        # 고객용 화면(홈·무료·결제 성공/실패·법적 고지)은 하나의 디자인 체계(home.css)로 통일한다.
        for rel in ("templates/payment_success.html", "templates/payment_fail.html",
                    "templates/legal.html"):
            body = _read(rel)
            self.assertIn("/static/home.css", body)
            self.assertNotIn("/static/app.css", body)

    def test_admin_pages_use_app_css(self):
        for rel in ("templates/admin_orders.html", "templates/admin_order_detail.html"):
            self.assertIn("/static/app.css", _read(rel))

    def test_product_notice_matches_payment_mode(self):
        for enabled, mode, expected, absent in (
            (False, "test", "결제 버튼은 비활성화", "현재 테스트 결제 모드"),
            (True, "test", "현재 테스트 결제 모드", "결제 버튼은 비활성화"),
            (True, "live", "결제 전에 상품·금액·전달기한", "현재 테스트 결제 모드"),
        ):
            with self.subTest(enabled=enabled, mode=mode):
                cfg = {"enabled": enabled, "mode": mode, "clientKey": "", "heldProducts": [], "deliveryEtas": {}}
                with patch.object(payments, "client_config", return_value=cfg):
                    body = self.c.get("/").get_data(as_text=True)
                self.assertIn(expected, body)
                self.assertNotIn(absent, body)


class HomeContentHonestyTest(unittest.TestCase):
    def test_payment_labels_follow_server_mode_in_both_steps(self):
        js = _read("static/app.js")
        products = js.split("function renderProducts()", 1)[1].split("// ---- 8단계", 1)[0]
        confirmation = js.split("// 완료 영역", 1)[1].split("function orderPayload()", 1)[0]
        self.assertIn('(window.PAY_CONFIG || {}).enabled', products)
        self.assertIn('window.PAY_CONFIG.mode === "live" ? "결제 진행" : "테스트 결제 진행"', products)
        self.assertIn('payCfg.mode === "live" ? "결제하기" : "테스트 결제하기"', confirmation)
        self.assertIn('결제 기능 준비 중', products)
        self.assertIn('결제 기능 준비 중', confirmation)

    def test_single_clear_input_area_precedes_explanation(self):
        html = _read("templates/index.html")
        js = _read("static/app.js")
        self.assertIn('id="start" tabindex="-1" aria-label="무료 사주 입력 영역"', html)
        self.assertLess(html.index('class="hero-form"'), html.index('class="hero-copy"'))
        self.assertIn('id="form-phase-label">무료 사주 입력', html)
        self.assertNotIn('class="form-journey"', html)
        self.assertNotIn('class="cta-link"', html)
        self.assertLess(html.index('name="consultation_type"'), html.index('name="alias"'))
        self.assertIn('current === 6 ? "무료 결과"', js)

    def test_home_shows_only_available_customer_flow(self):
        html = _read("templates/index.html")
        for name in ("내 노트", "궁합 초대 링크", "보고서 선물하기"):
            self.assertNotIn(name, html)
        self.assertIn('id="report"', html)
        self.assertIn('class="report-chapters"', html)
        self.assertIn('id="flow"', html)
        self.assertIn('class="journey-steps"', html)
        self.assertIn('id="trust"', html)
        self.assertNotIn('class="info-card"', html)
        self.assertIn('href="/privacy"', html)

    def test_home_has_clear_discovery_and_mobile_navigation(self):
        html = _read("templates/index.html")
        css = _read("static/home.css")
        for frag in ('class="top-nav"', 'class="hero-status"',
                     'class="hero-services"', 'class="mobile-dock"'):
            self.assertIn(frag, html)
        for target in ('href="#start"', 'href="#report"', 'href="#flow"'):
            self.assertIn(target, html)
        self.assertIn("position: fixed", css)
        self.assertIn("color-scheme: light", css)

    def test_reference_site_brand_and_claims_are_not_copied(self):
        blob = _read("templates/index.html") + _read("static/home.css")
        for copied in ("점신", "Jeomsin", "소름 돋는 미래 예측", "가장 정확한 사주 풀이"):
            self.assertNotIn(copied, blob)

    def test_no_placeholders_or_verified_claims(self):
        html = _read("templates/index.html")
        for bad in ("[입력]", "검증 완료", "정확도 100", "100% 정확", "전문가가 모두"):
            self.assertNotIn(bad, html)
        self.assertIn("전체 정확성은 독립 검증 전", html)

    def test_footer_uses_business_info_and_legal_links(self):
        html = _read("templates/index.html")
        footer = html[html.index('<footer class="foot">'):html.index("</footer>")]
        for frag in ("biz.name", "biz.pending", "/terms", "/privacy", "/refund"):
            self.assertIn(frag, footer)
        self.assertEqual(html.count("알파랩"), 0)


_BIZ_ENV = ("BIZ_NAME", "BIZ_REPRESENTATIVE", "BIZ_REG_NO", "BIZ_MAIL_ORDER_NO",
            "BIZ_ADDRESS", "BIZ_PHONE", "BIZ_EMAIL", "CANONICAL_HOST")


class _EnvCase(unittest.TestCase):
    def setUp(self):
        self._saved = {k: os.environ.get(k) for k in _BIZ_ENV}
        for k in _BIZ_ENV:
            os.environ.pop(k, None)
        self.c = saju_bot.app.test_client()

    def tearDown(self):
        for k, v in self._saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


class CanonicalRedirectTest(_EnvCase):
    APEX = {"base_url": "https://hengun.co.kr"}

    def test_no_redirect_when_env_unset(self):
        r = self.c.get("/", **self.APEX)
        self.assertEqual(r.status_code, 200)

    def test_apex_home_get_redirects_to_www(self):
        os.environ["CANONICAL_HOST"] = "www.hengun.co.kr"
        r = self.c.get("/", **self.APEX)
        self.assertEqual(r.status_code, 302)
        self.assertEqual(r.headers["Location"], "https://www.hengun.co.kr/")

    def test_www_and_other_hosts_not_redirected(self):
        os.environ["CANONICAL_HOST"] = "www.hengun.co.kr"
        for base in ("https://www.hengun.co.kr", "https://saju-bot.up.railway.app", "http://localhost"):
            self.assertEqual(self.c.get("/", base_url=base).status_code, 200, base)

    def test_invalid_canonical_host_ignored(self):
        for bad in ("hengun.co.kr", "evil.com/x", "www.a.com?x=1", "www.", "http://www.a.com"):
            os.environ["CANONICAL_HOST"] = bad
            self.assertEqual(self.c.get("/", **self.APEX).status_code, 200, bad)

    def test_payment_webhook_health_api_not_redirected_from_apex(self):
        os.environ["CANONICAL_HOST"] = "www.hengun.co.kr"
        for method, path in (("get", "/health"), ("get", "/payment/success"),
                             ("get", "/payment/fail"), ("post", "/webhooks/toss"),
                             ("post", "/free-insights"), ("post", "/api/orders")):
            r = getattr(self.c, method)(path, **self.APEX)
            self.assertNotIn(r.status_code, (301, 302, 303, 307, 308), path)


class LegalPagesTest(_EnvCase):
    def test_legal_pages_render_with_no_pending_markers(self):
        for path in ("/terms", "/privacy", "/refund"):
            r = self.c.get(path)
            self.assertEqual(r.status_code, 200, path)
            body = r.get_data(as_text=True)
            self.assertIn("/static/home.css", body)
            self.assertNotIn("/static/app.css", body)
        # 출시 준비 완료: 약관·개인정보·환불 모두 '입력 대기'(미확정)가 없다.
        # 국외 이전 보유·이용은 각 사업자 공식 방침을 반영해 더 이상 미확정으로 두지 않는다.
        for path in ("/terms", "/privacy", "/refund"):
            self.assertNotIn("입력 대기", self.c.get(path).get_data(as_text=True))

    def test_home_footer_shows_confirmed_business_info_and_links(self):
        # 사업자 식별 정보(상호·대표자·등록번호·신고번호·주소·전화·이메일)가 모두 확정되어
        # 홈 푸터에는 '입력 대기'가 남지 않는다. 미확정 문구는 법적 고지 페이지에만 남는다.
        body = self.c.get("/").get_data(as_text=True)
        self.assertNotIn("입력 대기", body)
        for link in ('href="/terms"', 'href="/privacy"', 'href="/refund"'):
            self.assertIn(link, body)
        self.assertIn("알파랩", body)

    def test_real_values_shown_and_escaped(self):
        os.environ["BIZ_REPRESENTATIVE"] = "홍길동"
        os.environ["BIZ_PHONE"] = "<script>alert(1)</script>"
        body = self.c.get("/terms").get_data(as_text=True)
        self.assertIn("홍길동", body)
        self.assertNotIn("<script>alert(1)</script>", body)
        self.assertIn("&lt;script&gt;", body)

    def test_privacy_reflects_officer_and_report_process(self):
        body = self.c.get("/privacy").get_data(as_text=True)
        # 확정된 개인정보 보호책임자·연락처
        self.assertIn("오준영", body)
        self.assertIn("wroklabs@gmail.com", body)
        # 실제 운영: ChatGPT 초안 + 사람 검토, Gmail 직접 발송
        self.assertIn("ChatGPT", body)
        self.assertIn("Gmail", body)
        # 개인정보가 외부로 전달되며, 별칭을 뺐다고 익명이라 주장하지 않는다
        self.assertIn("OpenAI로 전달됩니다", body)
        self.assertIn("익명 정보가 아닙니다", body)
        # '자동 호출 없음'이 '외부 전달 없음'으로 오해되지 않게 명시
        self.assertIn("자동 호출 없음", body)
        # 국외 이전은 법 근거(제28조의8)와 받는 자·국가를 공식 사실로 밝힌다.
        self.assertIn("제28조의8", body)
        self.assertIn("OpenAI OpCo, LLC", body)
        self.assertIn("Google LLC", body)
        # 보유·이용은 각 사업자 공식 방침을 반영하되 '모델 개선 꺼짐'을 단정하지 않고,
        # 고정 보유일·자동 삭제를 약속하지 않는다(미확정 문구도 남기지 않는다).
        self.assertIn("모델 개선에 이용될 수 있", body)
        self.assertIn("그 이용이 꺼져 있다고 단정하지 않", body)
        self.assertNotIn("입력 대기", body)

    def test_confirmed_reg_no_shown_and_no_invented_mail_order_no(self):
        # 사업자등록번호는 확정값(564-05-02583)으로 표기한다. 환불 문안은 완성되어
        # '입력 대기'가 없고, '일절/무조건 환불 불가' 문구는 쓰지 않는다.
        body = self.c.get("/refund").get_data(as_text=True)
        self.assertIn("564-05-02583", body)
        self.assertNotIn("입력 대기", body)
        self.assertNotIn("무조건 환불 불가", body)
        self.assertNotIn("환불이 불가능", body)


class FreePayloadWarningsTest(unittest.TestCase):
    """/free-insights 응답이 화면에 반영할 경고·정확도 안내를 실제로 담고 있는지."""

    def setUp(self):
        self.c = saju_bot.app.test_client()

    def _post(self, **over):
        body = {"calendar": "solar", "birth_date": "1990-01-01", "birth_time": "14:30",
                "gender": "남", "is_leap_month": False,
                "birth_place": {"country": "KR", "city": "서울", "longitude": 126.978},
                "alias": "별칭", "topics": ["애정"]}
        body.update(over)
        return self.c.post("/free-insights", json=body)

    def test_jieqi_boundary_note_near_ipchun(self):
        # 2012-02-04 19:23 서울 = 입춘(18:22:24 CST) 직후 → 절입 경계 경고가 무료 결과 notes 에 표시.
        j = self._post(birth_date="2012-02-04", birth_time="19:23").get_json()
        self.assertTrue(any("절입" in n for n in j["insight"]["notes"]))

    def test_no_jieqi_note_away_from_boundary(self):
        j = self._post(birth_date="2012-02-04", birth_time="12:00").get_json()
        self.assertFalse(any("절입" in n for n in j["insight"]["notes"]))

    def test_accuracy_note_present_and_not_claiming_verified(self):
        r = self._post()
        self.assertEqual(r.status_code, 200)
        j = r.get_json()
        note = j["saju"]["accuracy_note"]
        self.assertIn("독립 기준 교차검증 전까지 확정되지 않았습니다", note)
        self.assertEqual(j["insight"]["verification"], "NOT_VERIFIED")

    def test_unknown_time_warning(self):
        j = self._post(birth_time=None).get_json()
        self.assertIsNone(j["saju"]["pillars"]["time"])
        self.assertTrue(any("시주" in n and "계산하지 않았" in n for n in j["insight"]["notes"]))

    def test_late_night_boundary_warning(self):
        # 서울 경도로 진태양시 보정하면 23:30 은 22시대로 내려가므로, 보정 없는(지역 모름) 입력으로 검사한다.
        j = self._post(birth_time="23:30", birth_place={"country": "KR", "city": ""}).get_json()
        self.assertTrue(j["saju"]["boundary_warning"])
        self.assertTrue(any("밤 11시대" in n for n in j["insight"]["notes"]))

    def test_unknown_region_does_not_send_longitude(self):
        body = {"calendar": "solar", "birth_date": "1990-01-01", "birth_time": "14:30", "gender": "남",
                "birth_place": {"country": "KR", "city": ""}}
        j = self.c.post("/free-insights", json=body).get_json()
        self.assertTrue(j["saju"]["needs_confirmation"])
        self.assertFalse(j["saju"]["time_correction"]["applied"])

    def test_free_insights_does_not_create_orders(self):
        before = len(getattr(saju_bot.ORDER_STORE, "_orders", {}) or {})
        self._post()
        after = len(getattr(saju_bot.ORDER_STORE, "_orders", {}) or {})
        self.assertEqual(before, after)


class ClientCodeSafetyTest(unittest.TestCase):
    def test_no_browser_storage_or_url_leak(self):
        blob = _read("static/app.js") + _read("templates/index.html")
        for bad in ("localStorage", "sessionStorage", "indexedDB", "document.cookie",
                    "history.pushState", "history.replaceState", "location.search", "location.hash =",
                    "?birth", "?alias", "?email"):
            self.assertNotIn(bad, blob, bad)

    def test_no_console_log_of_customer_data(self):
        js = _read("static/app.js")
        self.assertNotIn("console.log", js)
        self.assertNotIn("console.debug", js)
        self.assertNotIn("console.info", js)

    def test_server_values_rendered_as_text(self):
        js = _read("static/app.js")
        a = js.index("function renderMyeongsikInto")
        b = js.index("// ---- 무료 사주 요약 화면 ----")
        self.assertNotIn("innerHTML", js[a:b])
        a = js.index("function row(label, value)")
        b = js.index("function orderPayload")
        self.assertNotIn("innerHTML = html", js[a:b])
        self.assertIn("accuracy_note", js)

    def test_notes_rendered_right_after_myeongsik(self):
        js = _read("static/app.js")
        i = js.index("box.appendChild(ms);")
        self.assertIn("ins.notes", js[i:i + 200])


class PriceCanonicalTest(unittest.TestCase):
    """화면 가격 표시가 서버 정본(payments.PRODUCTS)과 어긋나지 않는지."""

    def test_displayed_prices_match_server(self):
        js = _read("static/app.js")
        code_map = dict(re.findall(r'(\w+_\d+):\s*"([A-Z_]+)"', js[js.index("var PRODUCT_CODE"):]))
        shown = {}
        for pid, price in re.findall(r'id:\s*"(\w+)",\s*name:[^}]*?price:\s*"([\d,]+)원"', js):
            shown[pid] = int(price.replace(",", ""))
        self.assertEqual(len(code_map), 6)
        for pid, code in code_map.items():
            self.assertIn(pid, shown, pid)
            self.assertEqual(shown[pid], payments.PRODUCTS[code]["amount"], pid)

    def test_order_amount_not_sent_from_client(self):
        js = _read("static/app.js")
        a = js.index("function orderPayload")
        b = js.index("function logPayError")
        self.assertNotIn("amount", js[a:b])


class PurchaseFlowTest(unittest.TestCase):
    """고민별 진입 카드 → 무료 결과 → 보고서 선택 안내(HENGUN_PURCHASE_FLOW_001)."""

    def test_concern_cards_replace_type_links_and_map_to_existing_inputs(self):
        html = _read("templates/index.html")
        js = _read("static/app.js")
        hero = html[html.index('class="hero-services"'):html.index('class="hero-preview"')]
        for key, label, sub in (("work", "일과 직업", "나에게 맞는 일하는 방식"),
                                ("love", "연애와 관계", "반복되는 관계 패턴"),
                                ("self", "성향과 강점", "잘하는 것과 소모되는 것")):
            self.assertIn('data-concern="%s"' % key, hero)
            self.assertIn(label, hero)
            self.assertIn(sub, hero)
        self.assertEqual(hero.count('class="concern-card"'), 3)
        self.assertNotIn("두 사람의 관계 이해", html)  # 미구현 두 사람 분석 홍보 제거
        concerns = js[js.index("var CONCERNS"):js.index("var activeConcern")]
        self.assertIn('topic: "직업"', concerns)
        self.assertIn('topic: "애정"', concerns)
        self.assertIn('type: "종합"', concerns)
        # 카드 값은 실제 입력 요소에 존재해야 한다.
        self.assertIn('name="topics" value="직업"', html)
        self.assertIn('name="topics" value="애정"', html)
        self.assertIn('name="consultation_type" value="종합"', html)

    def test_concern_only_turns_on_and_never_resets_other_inputs(self):
        js = _read("static/app.js")
        seg = js[js.index("function applyConcern"):js.index("// 고민 입력(5단계) 건너뛰기")]
        self.assertIn("input.checked = true", seg)
        for bad in ("form.reset", ".checked = false", '.value = ""', "birth_date"):
            self.assertNotIn(bad, seg, bad)
        # 표시 문구는 실제 체크 상태에서 다시 계산된다.
        self.assertIn("concernApplied(activeConcern)", js)
        self.assertIn('id="concern-note"', _read("templates/index.html"))

    def test_free_result_requests_ignore_stale_responses(self):
        js = _read("static/app.js")
        seg = js[js.index("function onEnter"):js.index("var started = false")]
        self.assertIn("invalidateFreeResult();", seg)
        self.assertIn("if (seq !== freeReqSeq) return;", seg)
        inv = js[js.index("function invalidateFreeResult"):js.index("function onEnter")]
        self.assertIn("lastSaju = null", inv)
        self.assertIn("freeReqSeq++", inv)

    def test_pair_type_notice_is_honest(self):
        html = _read("templates/index.html")
        self.assertIn("한 사람의 명식만 계산합니다", html)
        self.assertIn("아직 제공하지 않습니다", html)

    def test_skip_to_free_result_keeps_inputs_optional(self):
        html = _read("templates/index.html")
        js = _read("static/app.js")
        step5 = html[html.index('data-step="5"'):html.index('data-step="6"')]
        self.assertIn('id="skip-to-free"', step5)
        self.assertIn("건너뛰고 무료 결과 보기", step5)
        self.assertIn("구체적인 질문 (선택)", step5)
        self.assertIn("관심 주제 (선택)", step5)
        seg = js[js.index('var skipBtn'):js.index("// 큰 글씨")]
        self.assertIn("show(6)", seg)
        self.assertNotIn(".value =", seg)
        # 무료 계산 요청 계약은 그대로(질문·상황 미전송).
        fp = js[js.index("function freeResultPayload"):js.index("// 무료 결과 요청 순번")]
        self.assertNotIn("question", fp)
        self.assertNotIn("situation", fp)
        for bad in ("1분 완성", "즉시 보고서"):
            self.assertNotIn(bad, html + js)

    def test_upsell_compares_free_basic_deep_in_one_area(self):
        js = _read("static/app.js")
        seg = js[js.index("function freeScope"):js.index("function syncPaidExtra")]
        self.assertIn("무료 결과를 먼저 확인하고, 더 정리하고 싶은 내용이 있을 때 선택하세요.", seg)
        self.assertEqual(seg.count('el("div", "cmp")'), 1)  # 비교 영역은 하나
        self.assertIn("cmp.appendChild(freeCmpCard(ins));", seg)
        self.assertIn("PDF 파일을 이메일로", js)
        self.assertIn("upsellModeNote()", seg)
        self.assertIn("보장하지 않아요", seg)
        for bad in ("샘플", "미리보기 PDF", "질문 1회", "재상담", "전문가 검수", "합격", "대박"):
            self.assertNotIn(bad, seg, bad)

    def test_deep_compare_does_not_promise_appendix(self):
        # DEEP 작성 지침은 '기술 근거 부록'을 금지한다(EXPERT 만 허용). 비교 안내도 부록을 약속하지 않는다.
        import admin
        js = _read("static/app.js")
        deep = js[js.index('cmpCard(productById("deep_39000")'):js.index('"심층 보고서 선택"')]
        self.assertNotIn("부록", deep)
        self.assertIn("목차와 쉬운 말로 정리한 해석", deep)
        guide = admin._easy_language_guide(admin._REPORT_SPECS["DEEP"])
        self.assertIn("'기술 근거 부록'을 만들지 말고", guide)

    def test_mobile_shows_concern_cards_before_form(self):
        # 모바일(767px 이하)에서만 소개 영역(고민 카드 포함)을 입력폼 위로 올리고 긴 소개는 접는다.
        css = _read("static/home.css")
        html = _read("templates/index.html")
        mobile = css[css.index("/* 모바일에서도 다음 행동이 항상 보이도록"):css.index("@media (max-width: 360px)")]
        self.assertIn(".hero-copy { order: -1;", mobile)
        self.assertIn(".hero-lead, .hero-preview", mobile)
        self.assertNotIn(".hero-services { display: none", mobile)
        self.assertNotIn("order: -1", css[:css.index("/* 모바일에서도 다음 행동이 항상 보이도록")])  # PC 배치 유지
        # 같은 카드 DOM 재사용: 카드·안내 요소는 한 번만 존재한다.
        self.assertEqual(html.count('class="concern-card"'), 3)
        self.assertEqual(html.count('id="concern-note"'), 1)
        # DOM 순서(입력폼 → 소개)는 그대로다(PC 2단 배치).
        self.assertLess(html.index('class="hero-form"'), html.index('class="hero-copy"'))

    def test_upsell_mode_note_follows_pay_config(self):
        js = _read("static/app.js")
        seg = js[js.index("function upsellModeNote"):js.index("function buildUpsellArea")]
        self.assertIn("!cfg.enabled", seg)
        self.assertIn('cfg.mode !== "live"', seg)
        self.assertIn("결제 기능 준비 중", seg)
        self.assertIn("테스트 결제 모드", seg)

    def test_new_styles_present_and_scoped(self):
        css = _read("static/home.css")
        for frag in (".concern-card", ".concern-note", ".skip-box", ".cmp-card.cmp-free", ".cmp-deliver"):
            self.assertIn(frag, css)
        # 결제 성공/실패·법적 고지 화면은 새 클래스를 쓰지 않는다(공용 스타일 회귀 방지).
        for rel in ("templates/payment_success.html", "templates/payment_fail.html", "templates/legal.html"):
            body = _read(rel)
            for cls in ("concern-", "skip-box", "cmp-"):
                self.assertNotIn(cls, body)


class ReadabilityStepsTest(unittest.TestCase):
    """HENGUN_UI_READABILITY_003: 입력 영역 글꼴·크기, 중복 제목, 8단계 묶음·수정 이동, 무료/유료 분기."""

    def test_form_uses_system_sans_scoped_to_home_form(self):
        css = _read("static/home.css")
        block = css[css.index("/* ---- 입력·결과 영역(1~8단계) 가독성"):]
        self.assertIn('--ui-sans: -apple-system', block)
        self.assertIn('"Apple SD Gothic Neo", "Malgun Gothic"', block)
        self.assertIn(".hero-form h2, .hero-form h3, .hero-form h4", block)
        # 새 규칙은 모두 홈 입력 영역(.hero-form)·8단계 묶음에만 적용한다(공용 .app/.summary/.srow 직접 변경 금지).
        body = re.sub(r"/\*.*?\*/", "", block, flags=re.S)
        body = re.sub(r"@media[^{]*\{", "", body)
        selectors = [sel.strip() for chunk in re.findall(r"([^{}]+)\{", body) for sel in chunk.split(",")]
        self.assertTrue(selectors)
        for sel in selectors:
            if sel.startswith("--") or not sel:
                continue
            self.assertTrue(sel.startswith((".hero-form", ".form-head", ".sgroup", ".free-actions")), sel)
        # 로고·대표 제목의 명조체는 유지한다.
        self.assertIn('.brand { display: inline-flex; align-items: center; gap: .6rem; font-family: "Noto Serif KR"', css)
        self.assertIn('h1, h2, h3, h4 { font-family: "Noto Serif KR"', css)

    def test_hidden_attribute_wins_and_minimum_sizes(self):
        css = _read("static/home.css")
        self.assertIn(".hero-form [hidden] { display: none !important; }", css)
        self.assertIn(".hero-form .fr-label, .hero-form .badge, .hero-form .cmp-note", css)
        self.assertIn(".hero-form .edit-btn { flex: 0 0 auto; min-height: 48px;", css)

    def test_duplicate_form_heading_removed(self):
        html = _read("templates/index.html")
        self.assertNotIn("<h2>나의 사주 살펴보기</h2>", html)
        head = html[html.index('class="form-head"'):html.index('class="progress"')]
        self.assertIn('id="form-phase-label"', head)
        self.assertIn('id="step-label"', head)

    def test_step8_groups_edit_and_free_paid_split(self):
        js = _read("static/app.js")
        seg = js[js.index("function goEdit"):js.index("function orderPayload")]
        for title in ('confirmGroup("출생정보")', 'confirmGroup("관심사")', 'confirmGroup("선택 상품")'):
            self.assertIn(title, seg)
        self.assertIn('if (val("alias")) gBirth.appendChild(editRow("별칭"', seg)
        self.assertNotIn("(미입력)", seg)
        for label, step in (("출생 정보", 2), ("출생시간 상태", 3), ("출생 지역", 4),
                            ("상담 유형", 1), ("관심 주제", 5), ("선택 상품", 7), ("수령 이메일", 7)):
            self.assertIn('editRow("%s"' % label, seg)
            self.assertIn(", %d)" % step, seg[seg.index('editRow("%s"' % label):][:120])
        # goEdit 은 단계 이동만 하고 값을 지우지 않는다.
        go = js[js.index("function goEdit"):js.index("function editRow")]
        self.assertNotIn(".value =", go)
        self.assertNotIn("selectedProduct =", go)
        # 무료: 발송 기간·결제 전 안내 제외, 화면 확인 + 두 버튼
        free = seg[seg.index("} else {\n    gProd"):seg.index("box.appendChild(gProd)")]
        self.assertIn("화면에서 바로 확인", free)
        self.assertIn("termsHint.hidden = !paid", seg)
        self.assertIn('"btn primary", "무료 결과 다시 보기"', seg)
        self.assertIn('"btn ghost", "입력 수정"', seg)
        # 유료: 전달기한·전달 안내·이메일·동의·결제 진입 제한 유지
        self.assertIn('row("예상 발송 기간", etaText(pr))', seg)
        self.assertIn('el("p", "fr-note", DELIVERY_NOTE)', seg)
        self.assertIn("agree-cross-border", seg)
        self.assertIn("isHeldLive(selectedProduct)", seg)
        html = _read("templates/index.html")
        self.assertIn('id="pay-terms-hint"', html)
        step8 = html[html.index('data-step="8"'):html.index('<div class="nav">')]
        self.assertIn('class="disclaimer"', step8)   # 정확도 한계 고지는 항상 표시


if __name__ == "__main__":
    unittest.main()
