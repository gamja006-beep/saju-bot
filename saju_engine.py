"""사주(四柱, Four Pillars) 계산 엔진.

- 사주 4주(연·월·일·시) 산출: lunar_python (MIT, (c) 2020 6tail)
- 한국 양력↔음력 변환: korean_lunar_calendar (MIT, (c) usingsky/Jinil Lee)
  한국천문연구원(KASI) 기준 한국 음력을 사용한다.

원칙:
- 네트워크 호출 / 파일 쓰기 / 환경변수 접근 / subprocess / eval·exec 없음.
- 입력(생년월일·시간·성별)을 저장하거나 로그에 남기지 않는다.

계산 규약(실제 구현):
- 연·월주: 출생 벽시계 순간을 Asia/Seoul(역사적 표준시 1954-61 UTC+8:30, DST 1948-51/55-60/87-88
  포함)로 해석해, lunar_python 절기 기준 시간대(UTC+8)로 환산한 시각으로 절기 경계를 판정한다.
- 일·시주: 출생시간과 경도가 모두 있으면 진태양시(경도+균시차, DST/역사 표준시 반영) 보정 시각으로,
  경도가 없으면 벽시계(KST) 시각으로 계산한다(후자는 needs_confirmation 표시).
- 자시: 기본 sect=2(자정 전환). 보정 시각이 23시대면 sect=1/2 일·시주를 함께 제시하고 경고한다.
- 절입(12절) 분 경계에 근접하면 jieqi_boundary 경고를 낸다(초 단위 정밀도 미확인).

주의: 전체 정확성은 독립 한국 만세력 두 곳과의 교차검증(현재 GOLD 6/20) 전까지 검증되지 않았다.
"정확한 한국 만세력"으로 표시하거나 ACCURACY=PASS 로 판정하지 않는다.
"""

import datetime
from zoneinfo import ZoneInfo

from lunar_python import Solar
from lunar_python.util.LunarUtil import LunarUtil
from korean_lunar_calendar import KoreanLunarCalendar

from saju_time import compute_true_solar, TimeCorrectionError, LONGITUDE_MIN, LONGITUDE_MAX

SUPPORTED_YEAR_MIN = 1900

# 자시(子時) 규칙: sect=2 는 자정(00:00) 기준 일자 전환(기본값), sect=1 은 23:00 전환.
DEFAULT_SECT = 2

# 연·월주(절기) 판정 기준 시간대.
# - 한국 출생 벽시계 → 실제 순간: IANA Asia/Seoul(역사적 표준시 1954-61 UTC+8:30, DST 1948-51/87-88 반영).
# - lunar_python 절기 기준: 중국 표준시 UTC+8. 근거: util/ShouXingUtil 의 절기 계산이
#   `+ ONE_THIRD`(=1/3일=+8시간) 오프셋으로 Julian Day 를 만든다(qiHigh/qiLow/qiAccurate).
# 따라서 출생 순간을 Asia/Seoul→UTC+8 로 변환한 시각으로 연·월주 절기 경계를 판정한다.
# (벽시계 직접 투입이나 고정 1시간 차감이 아니라, 두 기준을 코드 근거로 맞춘 변환이다.)
_KST = ZoneInfo("Asia/Seoul")
_JIEQI_TZ = datetime.timezone(datetime.timedelta(hours=8))  # lunar_python 절기 기준(UTC+8)
# 월(月)이 바뀌는 12 절(節). 연(年)은 입춘에서 바뀐다. 이 경계에 분 단위로 근접하면 경고한다.
_JIE_12 = ("立春", "惊蛰", "清明", "立夏", "芒种", "小暑",
           "立秋", "白露", "寒露", "立冬", "大雪", "小寒")
# 절입 경계 경고 임계(초). 입력은 분 단위이고 절기 출처의 초 단위 정밀도가 확인되지 않았으므로,
# 이 범위 내 근접은 어느 쪽인지 임의 확정하지 않고 경고한다.
_JIEQI_WARN_SECONDS = 120


def _to_jieqi_instant(sy, sm, sd, hh, mm):
    """출생 civil(KST 벽시계) 순간을 lunar_python 절기 기준(UTC+8)의 naive datetime 으로 변환."""
    aware = datetime.datetime(sy, sm, sd, hh, mm, tzinfo=_KST)
    c = aware.astimezone(_JIEQI_TZ)
    return c.replace(tzinfo=None)


def _nearest_jie_seconds(lunar, birth_naive):
    """절기 기준 시각(UTC+8)에서 출생 순간과 가장 가까운 12절까지의 초 차이. 없으면 None."""
    try:
        table = lunar.getJieQiTable()
    except Exception:
        return None
    best = None
    for name, s in table.items():
        if not any(j in name for j in _JIE_12):
            continue
        try:
            st = datetime.datetime(s.getYear(), s.getMonth(), s.getDay(),
                                   s.getHour(), s.getMinute(), s.getSecond())
        except Exception:
            continue
        delta = abs((birth_naive - st).total_seconds())
        best = delta if best is None else min(best, delta)
    return best

GAN_KO = {
    "甲": "갑", "乙": "을", "丙": "병", "丁": "정", "戊": "무",
    "己": "기", "庚": "경", "辛": "신", "壬": "임", "癸": "계",
}
ZHI_KO = {
    "子": "자", "丑": "축", "寅": "인", "卯": "묘", "辰": "진", "巳": "사",
    "午": "오", "未": "미", "申": "신", "酉": "유", "戌": "술", "亥": "해",
}

# ---- 십신(十神)·지장간(地支藏干) 결정형 계산 ----
# 입력: 최종 확정된 pillars 의 천간/지지. 일간(日干) 기준으로만 계산하는 순수 함수다.
# 지장간 매핑은 lunar_python 의 검증된 상수(LunarUtil.ZHI_HIDE_GAN)를 그대로 사용한다.
_ZHI_HIDE_GAN = LunarUtil.ZHI_HIDE_GAN
_GAN_ELEMENT = {
    "甲": "목", "乙": "목", "丙": "화", "丁": "화", "戊": "토",
    "己": "토", "庚": "금", "辛": "금", "壬": "수", "癸": "수",
}
_GAN_YANG = frozenset(("甲", "丙", "戊", "庚", "壬"))  # 양간(나머지는 음간)
_SHENG = {"목": "화", "화": "토", "토": "금", "금": "수", "수": "목"}  # 오행 상생(生)
_KE = {"목": "토", "토": "수", "수": "화", "화": "금", "금": "목"}      # 오행 상극(克)
_TEN_GOD_KO = {
    "比肩": "비견", "劫財": "겁재", "食神": "식신", "傷官": "상관",
    "偏財": "편재", "正財": "정재", "偏官": "편관", "正官": "정관",
    "偏印": "편인", "正印": "정인",
}


def _ten_god(day_gan, other_gan):
    """일간(day_gan) 기준 other_gan 의 십신. 반환 {'hanja','ko'} 또는 None(미지 간)."""
    de = _GAN_ELEMENT.get(day_gan)
    oe = _GAN_ELEMENT.get(other_gan)
    if not de or not oe:
        return None
    same_pol = (day_gan in _GAN_YANG) == (other_gan in _GAN_YANG)
    if oe == de:                       # 같은 오행 -> 비겁
        h = "比肩" if same_pol else "劫財"
    elif _SHENG.get(de) == oe:         # 일간이 생함 -> 식상
        h = "食神" if same_pol else "傷官"
    elif _KE.get(de) == oe:            # 일간이 극함 -> 재성
        h = "偏財" if same_pol else "正財"
    elif _KE.get(oe) == de:            # 상대가 일간을 극함 -> 관살
        h = "偏官" if same_pol else "正官"
    elif _SHENG.get(oe) == de:         # 상대가 일간을 생함 -> 인성
        h = "偏印" if same_pol else "正印"
    else:
        return None
    return {"hanja": h, "ko": _TEN_GOD_KO[h]}


def _hidden_stems(zhi, day_gan):
    """지지(zhi)의 지장간(lunar_python 상수)과 각 지장간의 일간 기준 십신. 한자+한글 병기."""
    out = []
    for g in _ZHI_HIDE_GAN.get(zhi, []):
        out.append({
            "gan": g,
            "gan_ko": GAN_KO.get(g, ""),
            "ten_god": _ten_god(day_gan, g),
        })
    return out


def _attach_ten_gods(pillars):
    """최종 pillars 각 기둥에 천간 십신과 지지 지장간(+십신)을 제자리로 덧붙인다.

    - 일간 = 최종 일주 천간(pillars['day']['gan']). 일간 자신의 십신(比肩)도 포함한다.
    - 연·월(절기 기준)·일·시(진태양시 기준) EightChar 를 섞지 않고, 최종 pillars 에서 뽑은
      천간/지지만 입력으로 쓰는 순수 계산이다.
    - 시주가 없으면(출생시간 미상) 시주/시지 관련 값을 생성하지 않는다.
    """
    day = pillars.get("day") or {}
    day_gan = day.get("gan")
    if not day_gan:
        return
    for key in ("year", "month", "day", "time"):
        p = pillars.get(key)
        if not p:
            continue
        p["ten_god"] = _ten_god(day_gan, p.get("gan"))
        p["hidden_stems"] = _hidden_stems(p.get("zhi"), day_gan)


def _dae_un(ec_ym, gender_norm, has_time, uncertain):
    """대운(大運) 결정형 계산. 반드시 연·월주 EightChar(ec_ym)에서만, sect=2 로 계산한다.

    - 방향(순행/역행)·간지 배열은 연·월주 기준이라 출생시간 없이도 확정된다(배열은 월주 기준 순/역).
    - 기운(시작 연·월·시작나이)은 출생시간이 있을 때만 생성한다(없으면 start=None, 각 대운 start_age 생략).
    - index 0(기운 전 빈 stub)은 제외하고 실제 첫 대운부터 반환한다.
    - 절입 경계 등 확인 필요(uncertain)이거나 출생시간 미상이면 confirmation_required=True.
    - ec(진태양시 일·시주 객체)는 섞지 않는다. 정확도는 기존과 동일 NOT_VERIFIED.
    """
    gender_code = 1 if gender_norm == "남" else 0
    yun = ec_ym.getYun(gender_code, 2)  # sect=2 명시(엔진 자시 규약과 일치)
    forward = yun.isForward()
    periods = []
    for d in yun.getDaYun(9)[1:]:  # [1:] = index0(빈 stub) 제외, 첫 대운부터
        gz = d.getGanZhi()
        if not gz:
            continue
        item = {
            "ganzhi": gz, "gan": gz[0], "zhi": gz[1],
            "gan_ko": GAN_KO.get(gz[0], ""), "zhi_ko": ZHI_KO.get(gz[1], ""),
        }
        if has_time:
            item["start_age"] = d.getStartAge()
            item["start_year"] = d.getStartYear()
        periods.append(item)
    out = {
        "direction": "forward" if forward else "reverse",
        "direction_ko": "순행" if forward else "역행",
        "source": "ec_ym(sect=2)",
        "verification": "NOT_VERIFIED",
        "confirmation_required": bool(uncertain) or (not has_time),
        "periods": periods,
    }
    if has_time:
        out["start"] = {
            "years": yun.getStartYear(),
            "months": yun.getStartMonth(),
            "first_start_age": periods[0]["start_age"] if periods else None,
        }
    else:
        # 출생시간 미상: 시작나이·기운 시점 미생성(방향·배열만 내부 참고).
        out["start"] = None
    return out


class SajuInputError(ValueError):
    """사용자 입력 오류. 라우트 계층에서 HTTP 400으로 변환한다."""


def _pillar(gan, zhi):
    return {
        "ganzhi": "%s%s" % (gan, zhi),
        "gan": gan,
        "zhi": zhi,
        "gan_ko": GAN_KO.get(gan, ""),
        "zhi_ko": ZHI_KO.get(zhi, ""),
    }


def _day_time(ec):
    return {
        "day": _pillar(ec.getDayGan(), ec.getDayZhi()),
        "time": _pillar(ec.getTimeGan(), ec.getTimeZhi()),
    }


def _parse_date(birth_date):
    if not isinstance(birth_date, str) or len(birth_date) != 10 or birth_date[4] != "-" or birth_date[7] != "-":
        raise SajuInputError("birth_date는 'YYYY-MM-DD' 형식이어야 합니다.")
    try:
        y = int(birth_date[0:4])
        m = int(birth_date[5:7])
        d = int(birth_date[8:10])
    except ValueError:
        raise SajuInputError("birth_date는 'YYYY-MM-DD' 형식이어야 합니다.")
    if y < SUPPORTED_YEAR_MIN:
        raise SajuInputError("지원 출생연도는 %d년 이후입니다." % SUPPORTED_YEAR_MIN)
    if not (1 <= m <= 12):
        raise SajuInputError("월은 1-12 사이여야 합니다.")
    if not (1 <= d <= 31):
        raise SajuInputError("일은 1-31 사이여야 합니다.")
    return y, m, d


def _parse_time(birth_time):
    """반환: (has_time, hour, minute)."""
    if birth_time is None or birth_time == "":
        return False, 0, 0
    if not isinstance(birth_time, str) or len(birth_time) != 5 or birth_time[2] != ":":
        raise SajuInputError("birth_time은 'HH:MM' 형식이어야 합니다.")
    try:
        hh = int(birth_time[0:2])
        mm = int(birth_time[3:5])
    except ValueError:
        raise SajuInputError("birth_time은 'HH:MM' 형식이어야 합니다.")
    if not (0 <= hh <= 23 and 0 <= mm <= 59):
        raise SajuInputError("birth_time은 00:00-23:59 범위여야 합니다.")
    return True, hh, mm


def _normalize_gender(gender):
    mapping = {"남": "남", "여": "여", "male": "남", "female": "여", "m": "남", "f": "여"}
    if not isinstance(gender, str):
        raise SajuInputError("gender는 '남' 또는 '여'여야 합니다.")
    key = gender.strip().lower() if gender.strip().lower() in ("male", "female", "m", "f") else gender.strip()
    if key not in mapping:
        raise SajuInputError("gender는 '남' 또는 '여'여야 합니다.")
    return mapping[key]


def _korean_lunar_from_solar(ys, ms, ds):
    """한국천문연구원 기준 양력->음력 표시값. (lunarYear, lunarMonth, lunarDay, isLeap)."""
    cal = KoreanLunarCalendar()
    if not cal.setSolarDate(ys, ms, ds):
        raise SajuInputError("지원하지 않는 날짜입니다.")
    return cal.lunarYear, cal.lunarMonth, cal.lunarDay, bool(cal.isIntercalation)


def compute_saju(calendar="solar", birth_date=None, birth_time=None, gender=None,
                 is_leap_month=False, longitude=None):
    """사주 4주를 계산해 dict로 반환한다. 입력 오류는 SajuInputError를 던진다.

    한국 양력<->음력 변환은 KoreanLunarCalendar(KASI 기준)만 사용하고,
    사주 4주는 확정된 양력 날짜를 lunar_python 엔진에 넣어 계산한다.
    """
    if calendar not in ("solar", "lunar"):
        raise SajuInputError("calendar는 'solar' 또는 'lunar'여야 합니다.")

    if is_leap_month is None:
        is_leap_month = False
    if not isinstance(is_leap_month, bool):
        raise SajuInputError("is_leap_month는 boolean이어야 합니다.")
    if calendar == "solar" and is_leap_month:
        raise SajuInputError("is_leap_month는 음력(lunar)에서만 사용할 수 있습니다.")

    y, m, d = _parse_date(birth_date)
    has_time, hour, minute = _parse_time(birth_time)
    norm_gender = _normalize_gender(gender)

    if calendar == "solar":
        try:
            datetime.date(y, m, d)
        except ValueError:
            raise SajuInputError("존재하지 않는 양력 날짜입니다.")
        solar_y, solar_m, solar_d = y, m, d
        # 표시용 한국 음력(KASI 기준)
        lunar_y, lunar_m, lunar_d, lunar_leap = _korean_lunar_from_solar(solar_y, solar_m, solar_d)
    else:
        cal = KoreanLunarCalendar()
        if not cal.setLunarDate(y, m, d, is_leap_month):
            raise SajuInputError("존재하지 않는 음력 날짜 또는 윤달입니다.")
        solar_y, solar_m, solar_d = cal.solarYear, cal.solarMonth, cal.solarDay
        # 역변환(한국 음력)으로 입력과 일치하는지 검증
        back_y, back_m, back_d, back_leap = _korean_lunar_from_solar(solar_y, solar_m, solar_d)
        if (back_y, back_m, back_d, back_leap) != (y, m, d, is_leap_month):
            raise SajuInputError("존재하지 않는 음력 날짜 또는 윤달입니다.")
        lunar_y, lunar_m, lunar_d, lunar_leap = y, m, d, is_leap_month

    # 미래 출생일 거부(확정된 양력 날짜 기준)
    try:
        solar_date = datetime.date(solar_y, solar_m, solar_d)
    except ValueError:
        raise SajuInputError("존재하지 않는 양력 날짜입니다.")
    if solar_date > datetime.date.today():
        raise SajuInputError("미래 날짜는 입력할 수 없습니다.")

    # 진태양시 보정: 출생시간과 경도가 모두 있으면 보정된 시각으로 4주를 계산한다.
    # 보정은 사주 pillar 계산에만 적용하며, 위의 한국 음력 표시값은 바꾸지 않는다.
    eff_y, eff_m, eff_d = solar_y, solar_m, solar_d
    eff_hour, eff_minute, eff_second = hour, minute, 0
    time_correction = {"applied": False, "method": "none(wall-clock)"}
    needs_confirmation = False

    if has_time and longitude is not None:
        if not isinstance(longitude, (int, float)) or isinstance(longitude, bool):
            raise SajuInputError("longitude는 숫자여야 합니다.")
        if not (LONGITUDE_MIN <= longitude <= LONGITUDE_MAX):
            raise SajuInputError("경도는 %.1f~%.1f 범위여야 합니다." % (LONGITUDE_MIN, LONGITUDE_MAX))
        try:
            tc = compute_true_solar(datetime.date(solar_y, solar_m, solar_d), hour, minute, float(longitude))
        except TimeCorrectionError as e:
            raise SajuInputError(str(e))
        ts = tc.pop("_true_solar_dt")
        eff_y, eff_m, eff_d = ts.year, ts.month, ts.day
        eff_hour, eff_minute, eff_second = ts.hour, ts.minute, ts.second
        time_correction = tc
    elif has_time and longitude is None:
        # 경도 미입력: 벽시계 기준 계산을 유지하되 미보정임을 알린다.
        needs_confirmation = True

    # 일·시주: 진태양시·sect 규칙 그대로. 보정된(또는 벽시계) 시각을 lunar_python 에 투입.
    ec = Solar.fromYmdHms(eff_y, eff_m, eff_d, eff_hour, eff_minute, eff_second).getLunar().getEightChar()
    ec.setSect(DEFAULT_SECT)

    # 연·월주: 출생 순간을 절기 기준 시간대(UTC+8)로 변환한 뒤 그 시각으로 절기 경계를 판정한다.
    # 시간 미입력이면 정오(12:00)를 대표 시각으로 사용한다(그 날 절입이 있으면 아래에서 경고).
    ym_hh, ym_mm = (hour, minute) if has_time else (12, 0)
    ym_cst = _to_jieqi_instant(solar_y, solar_m, solar_d, ym_hh, ym_mm)
    lunar_ym = Solar.fromYmdHms(ym_cst.year, ym_cst.month, ym_cst.day,
                                ym_cst.hour, ym_cst.minute, ym_cst.second).getLunar()
    ec_ym = lunar_ym.getEightChar()

    pillars = {
        "year": _pillar(ec_ym.getYearGan(), ec_ym.getYearZhi()),
        "month": _pillar(ec_ym.getMonthGan(), ec_ym.getMonthZhi()),
        "day": _pillar(ec.getDayGan(), ec.getDayZhi()),
        "time": _pillar(ec.getTimeGan(), ec.getTimeZhi()) if has_time else None,
    }

    # 절입(12절) 경계 근접 경고: 연·월주를 임의 확정하지 않고 경고한다.
    # - 시간 입력: 가장 가까운 절까지 120초 이내면 경고(분 단위 입력·초 정밀도 미확인).
    # - 시간 미입력: 대표 정오 기준 12시간 이내에 절입이 있으면 하루 중 시간에 따라 달라질 수 있어 경고.
    jieqi_boundary = None
    _near = _nearest_jie_seconds(lunar_ym, ym_cst)
    if _near is not None and _near <= (_JIEQI_WARN_SECONDS if has_time else 12 * 3600):
        jieqi_boundary = {
            "type": "jieqi_minute_boundary" if has_time else "jieqi_day_unknown_time",
            "message": (
                "절입(월·연이 바뀌는 절기) 경계에 근접한 출생입니다. 절기 시각의 초 단위 정밀도가 "
                "확인되지 않아 연·월주가 달라질 수 있으니 참고로만 사용하세요."
                + ("" if has_time else " (출생 시간 미입력: 하루 중 시각에 따라 달라질 수 있습니다.)")
            ),
            "nearest_jie_seconds": int(_near),
        }

    boundary_warning = None
    if has_time and eff_hour == 23:
        ec.setSect(1)
        sect1 = _day_time(ec)
        ec.setSect(2)
        sect2 = _day_time(ec)
        boundary_warning = {
            "type": "late_zi_23h",
            "message": (
                "23시대(23:00-23:59) 출생은 자시(子時) 규칙에 따라 일주·시주가 달라질 수 있습니다. "
                "기본값은 sect=2(자정 00:00 전환)입니다."
            ),
            "sect1": sect1,
            "sect2": sect2,
        }
        # pillars 는 기본 sect=2 결과를 유지한다.
        pillars["day"] = sect2["day"]
        pillars["time"] = sect2["time"]

    # 최종 확정된 pillars(23시 sect·진태양시 반영)의 일간 기준으로 십신·지장간을 덧붙인다.
    _attach_ten_gods(pillars)

    # 대운: 연·월주 EightChar(ec_ym)에서만 sect=2 로 계산(일·시주 ec 미혼입). 절입/시간 경계면 확인 필요.
    dae_un = _dae_un(
        ec_ym, norm_gender, has_time,
        uncertain=bool(jieqi_boundary) or needs_confirmation or bool(boundary_warning),
    )

    lunar_text = "음력 %d년 %d월%s %d일" % (
        lunar_y, lunar_m, "(윤달)" if lunar_leap else "", lunar_d,
    )

    result = {
        "status": "ok",
        "input": {
            "calendar": calendar,
            "birth_date": birth_date,
            "birth_time": birth_time if has_time else None,
            "gender": norm_gender,
            "is_leap_month": is_leap_month,
        },
        "solar": {
            "year": solar_y,
            "month": solar_m,
            "day": solar_d,
            "time": birth_time if has_time else None,
        },
        "lunar": {
            "year": lunar_y,
            "month": lunar_m,
            "is_leap_month": lunar_leap,
            "day": lunar_d,
            "text": lunar_text,
            "source": "korean_lunar_calendar(KASI)",
        },
        "sect": DEFAULT_SECT,
        "convention": {
            # 연·월주 절기 판정: 출생 순간을 Asia/Seoul(역사적 표준시·DST) → UTC+8(절기 기준)으로 변환.
            "year_month_jieqi_tz": "Asia/Seoul->UTC+8(jieqi)",
            "day_time_timezone": "Asia/Seoul" if time_correction.get("applied") else "KST-wallclock",
            "longitude_correction": bool(time_correction.get("applied")),
            "historical_std_time": True,  # 연·월주는 항상 Asia/Seoul 역사적 표준시로 순간 환산
            "dst": True,
            "zi_rule": "sect=2(00:00)",
        },
        "time_correction": time_correction,
        "needs_confirmation": needs_confirmation,
        "pillars": pillars,
        "dae_un": dae_un,
        "boundary_warning": boundary_warning,
        "jieqi_boundary": jieqi_boundary,
        "accuracy_note": (
            "한국 음력 변환은 KASI 기준. 진태양시 보정 "
            + ("적용됨(경도+표준시/DST+균시차). " if time_correction.get("applied")
               else "미적용(경도 미입력 시 벽시계 기준). ")
            + "전체 정확성은 독립 기준 교차검증 전까지 확정되지 않았습니다."
        ),
    }

    tp = pillars["time"]["ganzhi"] if pillars["time"] else "미상"
    result["message"] = "사주 산출 완료: 연 %s 월 %s 일 %s 시 %s" % (
        pillars["year"]["ganzhi"],
        pillars["month"]["ganzhi"],
        pillars["day"]["ganzhi"],
        tp,
    )
    return result
