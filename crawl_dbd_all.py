import json
import os
import re
import time
from urllib.parse import unquote
from bs4 import BeautifulSoup, NavigableString
from playwright.sync_api import sync_playwright

# 수집 대상 URL 및 저장 경로 상수
PERKS_URL = "https://namu.wiki/w/DEAD%20BY%20DAYLIGHT/%EA%B8%B0%EC%88%A0/%EC%82%B4%EC%9D%B8%EB%A7%88"
KILLERS_URL = "https://namu.wiki/w/DEAD%20BY%20DAYLIGHT/%EC%82%B4%EC%9D%B8%EB%A7%88"
OUTPUT_DIR = "data"
OUTPUT_PATH = os.path.join(OUTPUT_DIR, "crawl_data.json")
EMPTY_VALUE = "정보없음"

STOP_SECTION_KEYWORDS = ["전설 캐릭터", "전설 스킨", "개발 중단", "더미 데이터", "미출시", "삭제된"]


# ==========================================
# 0. 공통 크롤링 및 파싱 유틸리티
# ==========================================

def save_json(data, filepath: str):
    """데이터를 지정된 경로(data/crawl_data.json)에 UTF-8 JSON으로 저장"""
    parent_dir = os.path.dirname(filepath)
    if parent_dir:
        os.makedirs(parent_dir, exist_ok=True)
    with open(filepath, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    print(f"[저장 완료] {filepath}")


def clean_text(text: str) -> str:
    """각주([1], [A] 등), [편집], 접기 문구 및 쪼개진 줄바꿈 정리"""
    if not text:
        return ""
    text = re.sub(r"\[[^\]]+\]", "", text)
    text = re.sub(r"\s*\n+\s*/\s*\n+\s*", " / ", text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def extract_clean_node_text(node) -> str:
    """인라인 태그는 줄바꿈 없이 이어 붙이고 블록 태그 경계에서만 줄바꿈 생성"""
    if node is None:
        return ""
    parts = []
    block_tags = {"p", "div", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "dd", "dt"}

    def walk(el):
        if isinstance(el, NavigableString):
            parts.append(str(el))
            return
        if el.name in ["script", "style", "video", "audio", "summary"]:
            return
        classes = el.get("class", [])
        if any("wiki-fn-content" in c for c in classes):
            return
        if el.name == "a" and el.get("href", "").startswith("#fn-"):
            return
        if el.name == "br":
            parts.append("\n")
            return

        is_block = el.name in block_tags
        if is_block:
            parts.append("\n")
        for child in el.children:
            walk(child)
        if is_block:
            parts.append("\n")

    walk(node)
    raw = "".join(parts)
    raw = re.sub(r"\[\s*(?:내용\s*|배경\s*사진\s*|구\s*프로필\s*사진\s*)?펼치기\s*·\s*접기\s*\]", "", raw)
    return clean_text(raw)


def detect_namu_heading(elem) -> tuple[int, str] | None:
    """나무위키 문단 제목 감지"""
    if elem.name in ["h2", "h3", "h4", "h5", "h6"]:
        raw = clean_text(elem.get_text(" ", strip=True))
        if not raw or raw == "목차":
            return None
        level = int(elem.name[1])
        m_num = re.match(r"^(\d+(?:\.\d+)*)\.\s*(.+)$", raw)
        if m_num:
            num_str, title = m_num.group(1), m_num.group(2)
            calc_level = min(6, num_str.count(".") + 2)
            return calc_level, title.replace("[편집]", "").strip()
        return level, raw.replace("[편집]", "").strip()

    if elem.name == "div":
        anchor = elem.find("a", id=re.compile(r"^s-\d+"), recursive=False)
        if anchor is None:
            for child in elem.find_all(["span", "div"], recursive=False):
                anchor = child.find("a", id=re.compile(r"^s-\d+"), recursive=False)
                if anchor:
                    break
        if anchor is not None:
            raw = clean_text(elem.get_text(" ", strip=True))
            if not raw or raw == "목차" or len(raw) > 80:
                return None
            sec_id = anchor.get("id", "s-1").replace("s-", "")
            level = min(6, sec_id.count(".") + 2)
            title = re.sub(r"^\d+(?:\.\d+)*\.\s*", "", raw).replace("[편집]", "").strip()
            if title:
                return level, title

    return None


def create_browser_context(playwright):
    """PC에 설치된 Chrome을 사용하여 봇 탐지를 우회하는 브라우저/컨텍스트 생성"""
    browser = playwright.chromium.launch(
        channel="chrome",
        headless=False,
        args=[
            "--no-sandbox",
            "--disable-setuid-sandbox",
            "--disable-blink-features=AutomationControlled",
        ],
    )
    context = browser.new_context(
        user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
    )
    return browser, context


def fetch_html(browser_or_page_or_context, url: str) -> BeautifulSoup:
    """이전 페이지 잔상/캐시를 차단하고 목표 문서가 렌더링된 뒤 HTML 로드"""
    target_decoded = unquote(url).split("#")[0]
    target_title = target_decoded.replace("https://namu.wiki/w/", "").replace("\u3000", " ").strip()
    expected_keyword = target_title.replace("(DEAD BY DAYLIGHT)", "").split("/")[0].strip()
    print(f"[접속 중] {target_decoded}")

    browser = None
    if hasattr(browser_or_page_or_context, "new_context"):
        browser = browser_or_page_or_context
    elif hasattr(browser_or_page_or_context, "browser") and browser_or_page_or_context.browser:
        browser = browser_or_page_or_context.browser
    elif hasattr(browser_or_page_or_context, "context") and browser_or_page_or_context.context.browser:
        browser = browser_or_page_or_context.context.browser

    fresh_context = None
    if browser is not None:
        fresh_context = browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36",
            ignore_https_errors=True,
        )
        temp_page = fresh_context.new_page()
    else:
        context = browser_or_page_or_context.context if hasattr(browser_or_page_or_context, "context") else browser_or_page_or_context
        temp_page = context.new_page()

    try:
        try:
            temp_page.goto("about:blank", timeout=10000)
        except Exception:
            pass

        temp_page.goto(url, wait_until="domcontentloaded", timeout=60000)

        for _ in range(30):
            title = temp_page.title()
            if "잠시만 기다리십시오" in title or "Just a moment" in title:
                print("  -> Cloudflare 보안 검사 대기 중...")
                time.sleep(1.0)
            else:
                break

        temp_page.wait_for_selector("h1", timeout=25000)

        try:
            temp_page.wait_for_load_state("networkidle", timeout=6000)
        except Exception:
            pass

        found = False
        for _ in range(10):
            try:
                h1_txt = (temp_page.locator("h1").first.inner_text(timeout=1000) or "").replace("\u3000", " ").strip()
                body_txt = (temp_page.locator("body").inner_text(timeout=1000) or "").replace("\u3000", " ")
                if expected_keyword and (expected_keyword in h1_txt or expected_keyword in body_txt):
                    found = True
                    break
            except Exception:
                pass
            time.sleep(0.5)

        if not found and expected_keyword:
            try:
                temp_page.reload(wait_until="domcontentloaded", timeout=60000)
                temp_page.wait_for_selector("h1", timeout=20000)
                time.sleep(1.5)
            except Exception:
                pass

        time.sleep(1.0)

        temp_page.evaluate("""
            document.querySelectorAll('details').forEach(d => d.open = true);
            window.scrollTo(0, document.body.scrollHeight);
        """)
        time.sleep(0.8)
        soup = BeautifulSoup(temp_page.content(), "html.parser")
    finally:
        temp_page.close()
        if fresh_context is not None:
            fresh_context.close()

    for tag in soup.select("nav, header, footer, aside"):
        tag.decompose()
    return soup


def parse_killer_perks_from_soup(soup: BeautifulSoup) -> list[dict]:
    """DEAD BY DAYLIGHT/기술/살인마 문서 전용 파서 (중첩 퍽 카드 표 대응)"""
    perks = []
    seen_names = set()
    current_character = "공용"
    skip_section = False

    ignore_headings = {
        "목차", "개요", "기술 분류", "살인마 기술 목록",
        "고유 기술", "오리지널 살인마", "라이선스 살인마",
    }

    section_map = {}
    for a in soup.select("a[href^='#s-']"):
        sec_id = a.get("href", "").lstrip("#")
        parent_span = a.find_parent("span")
        if parent_span:
            full_txt = clean_text(parent_span.get_text(" ", strip=True))
            m = re.match(r"^\d+(?:\.\d+)*\.?\s*(.+)$", full_txt)
            if m:
                section_map[sec_id] = m.group(1).strip()

    for elem in soup.find_all(["h2", "h3", "h4", "h5", "h6", "a", "table"]):
        if elem.name == "a" and elem.get("id", "").startswith("s-"):
            sec_id = elem.get("id", "")
            heading_clean = section_map.get(sec_id, "")
            if heading_clean:
                if any(kw in heading_clean for kw in STOP_SECTION_KEYWORDS):
                    skip_section = True
                elif heading_clean in ["공용 기술", "라이선스 만료"]:
                    skip_section = False
                    current_character = "공용"
                elif heading_clean not in ignore_headings:
                    skip_section = False
                    current_character = heading_clean
            continue

        h_info = detect_namu_heading(elem)
        if h_info is not None:
            _, heading = h_info
            heading_clean = re.sub(r"^\d+(?:\.\d+)*\.?\s*", "", heading).strip()
            if any(kw in heading_clean for kw in STOP_SECTION_KEYWORDS):
                skip_section = True
            elif heading_clean in ["공용 기술", "라이선스 만료"]:
                skip_section = False
                current_character = "공용"
            elif heading_clean and heading_clean not in ignore_headings:
                skip_section = False
                current_character = heading_clean
            continue

        if elem.name == "table" and not skip_section:
            rows = [tr for tr in elem.find_all("tr") if tr.find_parent("table") == elem]
            if not rows:
                continue

            table_flat = clean_text(elem.get_text(" ", strip=True))
            if "시스템" in table_flat and "DLC" in table_flat and "공물" in table_flat:
                continue
            if len(rows) == 1 and "살인마 기술" in table_flat and "생존자 기술" in table_flat:
                continue

            grid = []
            for tr in rows:
                cells = [extract_clean_node_text(c) for c in tr.find_all(["th", "td"], recursive=False)]
                grid.append(cells)

            for r_idx, row in enumerate(grid):
                for c_idx, cell_txt in enumerate(row):
                    if not cell_txt:
                        continue

                    lines = [
                        ln.strip() for ln in cell_txt.split("\n")
                        if ln.strip() and not re.fullmatch(r"\[\s*(?:내용\s*|각주\s*)?펼치기\s*·\s*접기\s*\]", ln.strip())
                    ]
                    if len(lines) < 2:
                        continue

                    kor_perk, eng_perk, body_start_idx = "", "", 0
                    if re.fullmatch(r"[A-Z][A-Z0-9\s\:\-\'\!\?\.]{2,}", lines[1]):
                        kor_perk = lines[0].strip()
                        eng_perk = lines[1].strip()
                        body_start_idx = 2
                    else:
                        m_same = re.match(
                            r"^([가-힣0-9\s\:\-\'\!\?\.·]+?)\s+([A-Z][A-Z0-9\s\:\-\'\!\?\.]{2,})$",
                            lines[0],
                        )
                        if m_same:
                            kor_perk = m_same.group(1).strip()
                            eng_perk = m_same.group(2).strip()
                            body_start_idx = 1

                    if not kor_perk:
                        continue

                    formatted_name = f"{kor_perk}({eng_perk})" if eng_perk else kor_perk
                    if formatted_name in seen_names:
                        continue

                    base_effect = "\n".join(lines[body_start_idx:]).strip()
                    detail_note = ""
                    if r_idx + 1 < len(grid) and c_idx < len(grid[r_idx + 1]):
                        nxt_txt = grid[r_idx + 1][c_idx].strip()
                        nxt_lines = [l.strip() for l in nxt_txt.split("\n") if l.strip()]
                        is_another_perk = len(nxt_lines) >= 2 and re.fullmatch(
                            r"[A-Z][A-Z0-9\s\:\-\'\!\?\.]{2,}", nxt_lines[1]
                        )
                        if not is_another_perk and len(nxt_txt) >= 10:
                            detail_note = nxt_txt

                    effect_str = clean_text("\n\n".join([p for p in [base_effect, detail_note] if p]))
                    if effect_str and len(effect_str) >= 10:
                        seen_names.add(formatted_name)
                        perks.append({
                            "퍽 이름": formatted_name,
                            "전승자": current_character if current_character else EMPTY_VALUE,
                            "효과": effect_str,
                        })

    return perks


# ==========================================
# 1. 살인마 퍽(Perks) 수집 및 정규화 함수
# ==========================================

def clean_perk_effect(effect: str) -> str:
    """퍽 효과 텍스트에서 불필요한 위키 메타 문구 정리"""
    if not effect:
        return EMPTY_VALUE
    lines = []
    for ln in effect.split("\n"):
        s = clean_text(ln)
        if not s or s == "[편집]":
            continue
        if "환생 레벨 3을 달성하여" in s:
            continue
        if re.fullmatch(r"\[\s*(?:내용\s*|각주\s*)?펼치기\s*·\s*접기\s*\]", s):
            continue
        lines.append(s)
    joined = "\n".join(lines).strip()
    return joined if joined else EMPTY_VALUE


def normalize_perks(raw_perks: list[dict]) -> list[dict]:
    """RAG용으로 깔끔하게 정규화 (중복 제거 및 '정보없음' 통일)"""
    normalized = []
    seen_keys = set()

    for item in raw_perks:
        perk_name = clean_text(str(item.get("퍽 이름", "")))
        inheritor = clean_text(str(item.get("전승자", "")))
        effect = clean_perk_effect(str(item.get("효과", "")))

        if not perk_name:
            continue

        dedup_key = f"{perk_name}||{inheritor}"
        if dedup_key in seen_keys:
            continue
        seen_keys.add(dedup_key)

        normalized.append({
            "퍽 이름": perk_name if perk_name else EMPTY_VALUE,
            "전승자": inheritor if inheritor else EMPTY_VALUE,
            "효과": effect if effect else EMPTY_VALUE,
        })

    return normalized


def collect_killer_perks(browser) -> list[dict]:
    """살인마 퍽 전체 수집 실행"""
    print("=" * 60)
    print("1단계: 살인마 퍽(Perks) 데이터 수집 시작...")
    soup = fetch_html(browser, PERKS_URL)
    raw_perks = parse_killer_perks_from_soup(soup)
    perks = normalize_perks(raw_perks)

    print(f"-> 살인마 퍽 {len(perks)}개 추출 및 정규화 완료 ({unquote(PERKS_URL)})")
    for idx, perk in enumerate(perks, 1):
        preview = re.sub(r"\s+", " ", perk["효과"])[:60]
        print(f"  [{idx}] {perk['퍽 이름']} | 전승자: {perk['전승자']} | 효과: {preview}...")

    return perks


# ==========================================
# 2. 살인마(Killers) 상세 정보 수집 및 파싱 함수
# ==========================================

def get_killer_links(soup: BeautifulSoup) -> list[str]:
    """살인마 메인 문서에서 개별 살인마 문서 링크 추출 (중복 방지)"""
    links = []
    seen_urls = set()
    seen_names = set()
    started = False

    bad_exact = {
        "DEAD BY DAYLIGHT",
        "DEAD BY DAYLIGHT/살인마",
        "살인마",
        "오리지널 캐릭터",
        "라이선스 캐릭터",
        "전설 캐릭터",
    }

    for table in soup.find_all("table"):
        if table.find("table") is not None:
            continue
        table_text = table.get_text(" ", strip=True)
        if not started:
            if "트래퍼" in table_text:
                started = True
            else:
                continue
        if any(kw in table_text[:100] for kw in STOP_SECTION_KEYWORDS):
            break

        for cell in table.find_all(["td", "th"]):
            if cell.find("img") is None:
                continue
            cell_text = clean_text(cell.get_text(" ", strip=True))
            if any(kw in cell_text for kw in STOP_SECTION_KEYWORDS):
                continue

            for a in cell.find_all("a"):
                href = a.get("href", "")
                if not href.startswith("/w/"):
                    continue
                decoded = unquote(href).split("#")[0]
                doc_title = decoded.replace("/w/", "").strip()
                link_txt = clean_text(a.get_text(" ", strip=True))

                if not doc_title or doc_title in bad_exact or link_txt in bad_exact:
                    continue
                if any(b in doc_title for b in ["파일:", "분류:", "틀:", "DLC", "스토리"]):
                    continue

                char_key = doc_title.replace("(DEAD BY DAYLIGHT)", "").split("/")[-1].strip()
                is_killer_doc = (
                    decoded.startswith("/w/DEAD BY DAYLIGHT/살인마/")
                    or doc_title.endswith("(DEAD BY DAYLIGHT)")
                    or ("/" not in doc_title and 2 <= len(link_txt) <= 20)
                )
                if is_killer_doc and char_key not in seen_names:
                    full_url = f"https://namu.wiki{href.split('#')[0]}"
                    if full_url not in seen_urls:
                        seen_urls.add(full_url)
                        seen_names.add(char_key)
                        links.append(full_url)
                        break
    return links


def get_character_name(soup: BeautifulSoup) -> str:
    title_el = soup.select_one("h1")
    kor_name = ""
    if title_el:
        kor_name = clean_text(title_el.get_text(strip=True))
        kor_name = kor_name.replace("(DEAD BY DAYLIGHT)", "").split("/")[-1].strip()

    eng_name = ""
    for table in soup.select("table")[:6]:
        if table.find("table") is not None:
            continue
        for tr in table.find_all("tr")[:3]:
            row_text = extract_clean_node_text(tr)
            for line in row_text.split("\n"):
                line_s = line.strip()
                if line_s.upper() in ["DLC", "POWER", "PERKS", "TRIVIA", "ORIGINAL", "LICENSED"]:
                    continue
                if re.fullmatch(r"[A-Za-z][A-Za-z\s\-\'\.\"“”]{2,40}", line_s):
                    eng_name = line_s
                    break
            if eng_name:
                break
        if eng_name:
            break

    if kor_name and eng_name and eng_name.lower() not in kor_name.lower():
        return f"{kor_name}({eng_name})"
    return kor_name


def extract_killer_stats(soup: BeautifulSoup) -> dict:
    """살인마 상단 프로필 테이블에서 이동 속도(속도), 신장, 공포 범위 추출"""
    stats = {"이동 속도": "", "신장": "", "공포 범위": ""}
    size_labels = ["작음", "평균", "큼"]

    speed_re = re.compile(
        r"(?:\d{2,3}(?:\.\d+)?\s*%\s*[\|\/\(\~\,]\s*)?"
        r"[3456]\.\d+\s*m/s"
        r"(?:\s*[\|\/\(\~\,]\s*(?:\d{2,3}(?:\.\d+)?\s*%|[3456]\.\d+\s*m/s|[가-힣\s]+)\)?)*",
        re.IGNORECASE,
    )

    profile_tables = []
    for table in soup.find_all("table")[:20]:
        t_txt = clean_text(table.get_text(" ", strip=True))
        if "평범하지 않음" in t_txt or "굉장히 희귀함" in t_txt or "전승 기술" in t_txt:
            continue
        if ("공포 범위" in t_txt or "공포범위" in t_txt) and ("신장" in t_txt or "속도" in t_txt):
            profile_tables.append(table)

    profile_tables.sort(key=lambda t: len(t.get_text()))

    for table in profile_tables:
        rows = table.find_all("tr")

        for r_idx, tr in enumerate(rows):
            cells = [clean_text(c.get_text(" ", strip=True)) for c in tr.find_all(["th", "td"], recursive=False)]
            if not cells:
                continue

            for c_idx in range(len(cells) - 2):
                if cells[c_idx: c_idx + 3] == size_labels and not stats["신장"]:
                    if r_idx + 1 < len(rows):
                        next_tr = rows[r_idx + 1]
                        next_cells = [clean_text(c.get_text(" ", strip=True)) for c in next_tr.find_all(["th", "td"], recursive=False)]
                        target_next = next_cells[-3:] if len(next_cells) >= 3 else next_cells
                        for m_i, m_val in enumerate(target_next):
                            if m_val:
                                stats["신장"] = size_labels[m_i]
                                break

            for c_idx, cell in enumerate(cells):
                norm_cell = re.sub(r"\s+", "", cell)

                if norm_cell in ["이동속도", "속도", "기본이동속도"] and not stats["이동 속도"]:
                    candidates = cells[c_idx + 1:]
                    if r_idx + 1 < len(rows):
                        next_cells = [clean_text(c.get_text(" ", strip=True)) for c in rows[r_idx + 1].find_all(["th", "td"], recursive=False)]
                        if c_idx < len(next_cells):
                            candidates.insert(0, next_cells[c_idx])
                        candidates.extend(next_cells)
                    for cand in candidates:
                        m_sp = speed_re.search(cand)
                        if m_sp:
                            stats["이동 속도"] = m_sp.group(0).strip()
                            break
                        elif "가변" in cand and len(cand) < 15:
                            stats["이동 속도"] = cand.strip()
                            break

                elif norm_cell in ["신장", "키"] and not stats["신장"]:
                    for cand in cells[c_idx + 1:]:
                        if cand in ["작음", "평균", "보통", "큼", "매우 작음", "매우 큼"]:
                            stats["신장"] = cand
                            break

                elif norm_cell == "공포범위" and not stats["공포 범위"]:
                    candidates = cells[c_idx + 1:]
                    if r_idx + 1 < len(rows):
                        next_cells = [clean_text(c.get_text(" ", strip=True)) for c in rows[r_idx + 1].find_all(["th", "td"], recursive=False)]
                        if c_idx < len(next_cells):
                            candidates.insert(0, next_cells[c_idx])
                        candidates.extend(next_cells)
                    for cand in candidates:
                        if re.search(r"\d+\s*m|없음|가변", cand) and "m/s" not in cand and len(cand) < 40:
                            stats["공포 범위"] = re.sub(r"\n+", " / ", cand).strip()
                            break

        if not stats["이동 속도"]:
            flat_txt = clean_text(table.get_text(" ", strip=True))
            m_any_speed = speed_re.search(flat_txt)
            if m_any_speed:
                stats["이동 속도"] = m_any_speed.group(0).strip()

    return stats


def infer_base_speed_from_text(info: dict, full_doc_text: str) -> str:
    """프로필 표에 이동 속도가 누락된 경우, 본문 설명에서 기본 이동 속도를 추론"""
    combined = "\n".join([
        info.get("능력 세부 정보(Power Trivia)", ""),
        info.get("고유 능력 및 기술(Power)", ""),
        info.get("평가", ""),
        info.get("단점", ""),
        info.get("살인마 입장 공략", ""),
        full_doc_text,
    ])

    patterns = [
        r"기본\s*이동\s*속도\s*(?:[:는은이가]|\s)\s*([34]\.\d+\s*m/s)",
        r"([34]\.\d+\s*m/s)\s*로\s*기본\s*이동\s*속도",
        r"이동\s*속도가\s*([34]\.\d+\s*m/s)\s*로\s*다른\s*살인마",
        r"이동\s*속도도\s*[^.\n]{0,15}?([34]\.\d+\s*m/s)",
        r"([34]\.\d+\s*m/s)\s*(?:의\s*)?뚜벅이",
        r"이속이\s*([34]\.\d+)(?:\s*m/s)?\s*(?:라는|의\s*이속|살인마)",
        r"([34]\.[46])\s*의\s*(?:무능력\s*)?이동\s*속도",
        r"([34]\.[46])\s*뚜벅이",
    ]
    for pat in patterns:
        m = re.search(pat, combined, re.IGNORECASE)
        if m:
            val = m.group(1).strip().lower().replace(" ", "")
            if not val.endswith("m/s"):
                val += "m/s"
            return val

    if "4.6" in combined and ("뚜벅이" in combined or "기본 이동" in combined):
        return "4.6m/s"
    if "4.4" in combined and ("느린 이동 속도" in combined or "해그, 스피릿과 동일" in combined):
        return "4.4m/s"

    return ""


def format_table_clean(table_el) -> str:
    """표(table)를 중복 및 빈 헤더 없이 깔끔하게 텍스트화"""
    lines = []
    seen_rows = set()
    skip_exact = {"아이콘", "이름", "희귀도", "설명", "등급", "효과"}
    for tr in table_el.find_all("tr"):
        if tr.find_parent("table") != table_el:
            continue
        cells = []
        for cell in tr.find_all(["th", "td"], recursive=False):
            c_txt = re.sub(r"\n+", " ", extract_clean_node_text(cell)).strip()
            if c_txt and c_txt not in skip_exact:
                cells.append(c_txt)
        if cells:
            if set(cells).issubset({"애드온", "설명", "평가", "이름", "등급", "효과", "아이콘"}):
                continue
            row_str = " | ".join(cells)
            if row_str not in seen_rows:
                seen_rows.add(row_str)
                lines.append(row_str)
    return "\n".join(lines)


def split_power_and_trivia(power_text: str) -> tuple[str, str]:
    """고유 능력(Power) 본문과 능력 세부 정보(Power Trivia)를 분리"""
    if not power_text:
        return "", ""

    split_m = re.split(
        r"(?:능력\s*세부\s*정보\s*(?:\(Power\s*Trivia\))?|Power\s*Trivia|세부\s*수치|특수\s*능력\s*세부\s*정보)\s*",
        power_text,
        maxsplit=1,
    )
    if len(split_m) > 1 and split_m[1].strip():
        p_main = re.sub(r"^고유\s*능력\s*및\s*기술\s*(?:\(Power\))?\s*", "", split_m[0]).strip()
        return p_main, split_m[1].strip()

    p_main = re.sub(r"^고유\s*능력\s*및\s*기술\s*(?:\(Power\))?\s*", "", power_text).strip()
    stat_lines = []
    for line in p_main.split("\n"):
        line_s = line.strip()
        if not line_s or len(line_s) < 8:
            continue
        if re.search(r"\d+(?:\.\d+)?\s*(?:m/s|초|미터|m|%|개|차지|토큰)", line_s):
            stat_lines.append(line_s)

    trivia_part = "\n\n".join(stat_lines) if stat_lines else ""
    return p_main, trivia_part


def _append_unique_block(buf: list[str], text: str):
    """중복 블록 없이 누적"""
    t = (text or "").strip()
    if t and t not in buf:
        buf.append(t)


def parse_killer_detail(soup: BeautifulSoup) -> dict:
    """개별 살인마 문서 파싱 (애드온 목록 제외, 중복 키 없이 단일 문자열로 구성)"""
    stats = extract_killer_stats(soup)
    sections = {}
    h_stack = {2: "", 3: "", 4: "", 5: "", 6: ""}
    current_title = "_top_"
    buffer = []
    seen_chunks = set()
    started = False

    def flush():
        nonlocal buffer, seen_chunks
        if current_title != "_top_" and buffer:
            joined = clean_text("\n\n".join(buffer))
            if current_title in sections:
                sections[current_title] += "\n\n" + joined
            else:
                sections[current_title] = joined
        buffer = []
        seen_chunks = set()

    for toc in soup.select("[class*='toc'], #toc"):
        toc.decompose()
    for summary in soup.find_all("summary"):
        summary.decompose()

    block_tags = ["h2", "h3", "h4", "h5", "h6", "div", "p", "ul", "ol", "table", "blockquote"]

    for elem in soup.find_all(block_tags):
        heading_info = detect_namu_heading(elem)

        if heading_info is not None:
            level, heading_text = heading_info
            started = True
            flush()

            h_stack[level] = heading_text
            for l in range(level + 1, 7):
                h_stack[l] = ""

            active_titles = [h_stack[l] for l in range(2, level + 1) if h_stack[l]]
            current_title = " > ".join(active_titles)
            continue

        if not started:
            continue

        if elem.find_parent(["blockquote", "li"]) is not None:
            continue

        if elem.name != "table" and elem.find_parent("table") is not None:
            continue

        if elem.name == "div":
            if elem.find(block_tags) is not None:
                continue
            txt = extract_clean_node_text(elem)
        elif elem.name == "table":
            if elem.find("table") is not None:
                continue
            txt = format_table_clean(elem)
        else:
            txt = extract_clean_node_text(elem)

        txt = re.sub(r"^\[\s*펼치기\s*·\s*접기\s*\]$", "", txt).strip()
        if txt and txt not in seen_chunks:
            seen_chunks.add(txt)
            buffer.append(txt)

    flush()

    feature_parts = []
    power_parts = []
    trivia_parts = []
    eval_parts = []
    adv_bullet_parts = []
    disadv_bullet_parts = []
    killer_strategy_parts = []
    survivor_strategy_parts = []
    build_parts = []

    surv_keywords = [
        "상대법", "대처법", "대처", "생존자입장", "생존자시점",
        "생존자로서", "생존자측", "상대할", "피하는법", "카운터", "파훼"
    ]
    killer_keywords = [
        "공략", "운용", "운영법", "운영", "팁", "살인마입장", "살인마시점",
        "살인마로서", "살인마측", "플레이", "추격", "색적"
    ]
    build_keywords = ["기술", "퍽", "세팅", "빌드", "추천", "조합"]

    for sec_title, content_text in sections.items():
        if not content_text.strip():
            continue

        title_chain = [t.strip() for t in sec_title.split(">")]
        top_title = title_chain[0]
        leaf_title = title_chain[-1]
        norm_top = top_title.replace(" ", "")
        norm_leaf = leaf_title.replace(" ", "")
        norm_full = sec_title.replace(" ", "")

        if any(bad in norm_full for bad in [
            "애드온", "배경", "스토리", "패치노트", "패치내역", "역사", "여담",
            "기타", "버그", "외형", "코스튬", "업적", "처형", "추격음악", "테마곡"
        ]):
            continue

        if "특징" in norm_leaf or leaf_title == "개요":
            _append_unique_block(feature_parts, content_text)

        elif any(k in norm_leaf for k in ["무기&능력", "고유능력", "특수능력", "Power"]):
            power_part, trivia_part = split_power_and_trivia(content_text)
            _append_unique_block(power_parts, power_part)
            _append_unique_block(trivia_parts, trivia_part)
        elif any(k in norm_leaf for k in ["세부정보", "Trivia", "능력세부", "세부수치"]):
            _append_unique_block(trivia_parts, content_text)

        elif "장점" in norm_leaf and len(norm_leaf) <= 12:
            _append_unique_block(adv_bullet_parts, content_text)
        elif "단점" in norm_leaf and len(norm_leaf) <= 12:
            _append_unique_block(disadv_bullet_parts, content_text)

        elif any(k in norm_leaf for k in build_keywords):
            lines = [
                p for p in content_text.split("\n\n")
                if "환생 레벨 3을 달성하여" not in p
                and not re.search(r"\d+%\s*\(Ι\)|\d+초\s*\(Ι\)", p)
                and not p.strip().startswith("≪")
                and not p.strip().startswith('"')
                and not re.fullmatch(r"(?:애드온|설명|평가|\s|\||\.)+", p.strip())
                and not re.fullmatch(r"[가-힣\s]+\s+평가", p.strip())
                and "문단을 참고하십시오" not in p
                and "문서를 참고하십시오" not in p
            ]
            cleaned_build = "\n\n".join(lines).strip()
            if cleaned_build and cleaned_build != "설명":
                _append_unique_block(build_parts, f"[{leaf_title}]\n{cleaned_build}")

        elif any(k in norm_full for k in surv_keywords) or norm_leaf in ["생존자", "생존자플레이"]:
            generic_surv_titles = {
                "생존자", "상대법", "대처법", "대처", "생존자 입장",
                "생존자로서", "생존자로서 상대법", "생존자로서 공략", "생존자 시점", "생존자 입장 공략"
            }
            label = leaf_title if leaf_title not in generic_surv_titles else ""
            _append_unique_block(survivor_strategy_parts, f"[{label}]\n{content_text}" if label else content_text)

        elif any(k in norm_top for k in killer_keywords) or any(k in norm_leaf for k in killer_keywords) or norm_leaf in ["살인마", "살인마플레이"]:
            split_counter = re.split(
                r"\n+(?:[\*\-\•]?\s*(?:생존자(?:로서|\s*입장|\s*시점|\s*측)?\s*(?:상대법|대처법|대처|공략)?|상대법|대처법)\s*[\:\-]?\s*\n+)",
                content_text,
                maxsplit=1,
            )
            killer_txt = split_counter[0].strip()
            if killer_txt:
                generic_killer_titles = {
                    "살인마", "공략", "살인마 입장", "살인마로서", "살인마 입장 공략",
                    "운용", "운용법", "운영법", "운영", "팁"
                }
                label = leaf_title if leaf_title not in generic_killer_titles else ""
                _append_unique_block(killer_strategy_parts, f"[{label}]\n{killer_txt}" if label else killer_txt)

            if len(split_counter) > 1 and split_counter[1].strip():
                _append_unique_block(survivor_strategy_parts, split_counter[1].strip())

        elif any(k in norm_top for k in ["평가", "성능", "총평"]) or any(k in norm_leaf for k in ["평가", "총평"]):
            cleaned_eval = re.sub(r"^(?:대인전\s*\|\s*기동성[^\n]*\n+)+", "", content_text).strip()
            if not cleaned_eval or re.fullmatch(r"(?:대인전|기동성|견제와\s*운영|색적|난이도|총평|\s|\|)+", cleaned_eval):
                continue
            if leaf_title not in ["평가", "성능", "총평"]:
                _append_unique_block(eval_parts, f"[{leaf_title}]\n{cleaned_eval}")
            else:
                _append_unique_block(eval_parts, cleaned_eval)

    info = {
        "이름": get_character_name(soup),
        "이동 속도": stats["이동 속도"],
        "신장": stats["신장"],
        "공포 범위": stats["공포 범위"],
        "특징": "\n\n".join(feature_parts).strip(),
        "고유 능력 및 기술(Power)": "\n\n".join(power_parts).strip(),
        "능력 세부 정보(Power Trivia)": "\n\n".join(trivia_parts).strip(),
        "평가": "\n\n".join(eval_parts).strip(),
        "장점": "\n\n".join(adv_bullet_parts).strip(),
        "단점": "\n\n".join(disadv_bullet_parts).strip(),
        "살인마 입장 공략": "\n\n".join(killer_strategy_parts).strip(),
        "생존자 입장 공략": "\n\n".join(survivor_strategy_parts).strip(),
        "추천 세팅": "\n\n".join(build_parts).strip(),
    }

    if not info["이동 속도"]:
        info["이동 속도"] = infer_base_speed_from_text(info, soup.get_text(" ", strip=True))

    for key, val in info.items():
        if not val or not str(val).strip() or str(val).strip() in ["정보 없음", "정보없음"]:
            info[key] = EMPTY_VALUE

    return info


def collect_killers(browser) -> list[dict]:
    """살인마 전체 목록 및 개별 상세 정보 수집 실행"""
    print("\n" + "=" * 60)
    print("2단계: 살인마(Killers) 상세 정보 수집 시작...")
    killers = []
    seen_names = set()

    soup = fetch_html(browser, KILLERS_URL)
    links = get_killer_links(soup)
    print(f"-> 살인마 개별 문서 {len(links)}개 발견")

    for idx, link in enumerate(links, 1):
        try:
            detail_soup = fetch_html(browser, link)
            parsed = parse_killer_detail(detail_soup)
            if parsed["이름"] and parsed["이름"] != EMPTY_VALUE and parsed["이름"] not in seen_names:
                seen_names.add(parsed["이름"])
                killers.append(parsed)

                empty_fields = [k for k, v in parsed.items() if v == EMPTY_VALUE]
                empty_msg = f"⚠️ 비어있음: {', '.join(empty_fields)}" if empty_fields else "✅ 모든 항목 추출됨"

                print(
                    f"  [{idx}/{len(links)}] {parsed['이름']} | "
                    f"이속: {parsed['이동 속도']} | "
                    f"신장: {parsed['신장']} | "
                    f"공포범위: {parsed['공포 범위']} | "
                    f"{empty_msg}"
                )
            time.sleep(1.0)
        except Exception as e:
            print(f"[에러 - 살인마] {unquote(link)}: {e}")

    return killers


# ==========================================
# 3. app.py 호환 RAG 문서 리스트 변환 함수
# ==========================================

def _dedup_lines(text: str) -> str:
    """고유 능력과 능력 세부 정보 병합 시 중복 라인 제거"""
    if not text or text == EMPTY_VALUE:
        return ""
    seen = set()
    out = []
    for ln in text.split("\n"):
        s = ln.strip()
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    return "\n".join(out)


def build_rag_documents_for_app(killers: list[dict], perks: list[dict]) -> list[dict]:
    """
    app.py 및 embedding_service.py가 요구하는 표준 문서 리스트 스키마로 변환:
    [{"id": str, "title": str, "source": str, "content": str}, ...]
    """
    rag_docs = []

    # 1) 살인마 문서 변환 (살인마당 검색 밀도를 높이기 위해 3개의 논리적 문서로 분할)
    for k_idx, killer in enumerate(killers, 1):
        name = killer.get("이름", EMPTY_VALUE)
        speed = killer.get("이동 속도", EMPTY_VALUE)
        height = killer.get("신장", EMPTY_VALUE)
        terror = killer.get("공포 범위", EMPTY_VALUE)

        header = f"살인마: {name} | 이동 속도: {speed} | 신장: {height} | 공포 범위: {terror}"

        # [문서 A] 기본 스탯 + 고유 능력 + 세부 수치 (중복 제거)
        merged_power = _dedup_lines(
            f"{killer.get('고유 능력 및 기술(Power)', '')}\n\n{killer.get('능력 세부 정보(Power Trivia)', '')}"
        )
        part_a_lines = [
            header,
            f"기본 스펙: 이동 속도 {speed}, 신장 {height}, 공포 범위 {terror}",
        ]
        if merged_power:
            part_a_lines.append(f"\n[고유 능력 및 세부 정보]\n{merged_power}")

        rag_docs.append({
            "id": f"killer_{k_idx:02d}_power",
            "title": f"{name} - 기본 스탯 및 고유 능력",
            "source": f"나무위키 - DEAD BY DAYLIGHT/살인마 ({name})",
            "content": "\n".join(part_a_lines).strip(),
        })

        # [문서 B] 평가 + 장점 + 단점 (초보자 추천, 티어, 특징 질문 대응)
        part_b_sections = [header]
        for sec_key in ["평가", "장점", "단점"]:
            val = killer.get(sec_key, EMPTY_VALUE)
            if val and val != EMPTY_VALUE:
                part_b_sections.append(f"[{sec_key}]\n{val}")

        if len(part_b_sections) > 1:
            rag_docs.append({
                "id": f"killer_{k_idx:02d}_eval",
                "title": f"{name} - 성능 평가 및 장단점",
                "source": f"나무위키 - DEAD BY DAYLIGHT/살인마 ({name})",
                "content": "\n\n".join(part_b_sections).strip(),
            })

        # [문서 C] 살인마 입장 공략 + 생존자 입장 공략(상대법) + 추천 세팅
        part_c_sections = [header]
        for sec_key in ["살인마 입장 공략", "생존자 입장 공략", "추천 세팅"]:
            val = killer.get(sec_key, EMPTY_VALUE)
            if val and val != EMPTY_VALUE:
                part_c_sections.append(f"[{sec_key}]\n{val}")

        if len(part_c_sections) > 1:
            rag_docs.append({
                "id": f"killer_{k_idx:02d}_guide",
                "title": f"{name} - 운용 공략, 상대법 및 추천 퍽 세팅",
                "source": f"나무위키 - DEAD BY DAYLIGHT/살인마 ({name})",
                "content": "\n\n".join(part_c_sections).strip(),
            })

    # 2) 살인마 퍽 문서 변환
    for p_idx, perk in enumerate(perks, 1):
        p_name = perk.get("퍽 이름", EMPTY_VALUE)
        inheritor = perk.get("전승자", EMPTY_VALUE)
        effect = perk.get("효과", EMPTY_VALUE)

        content = (
            f"살인마 기술(퍽): {p_name}\n"
            f"전승 살인마: {inheritor}\n"
            f"효과: {effect}"
        )
        rag_docs.append({
            "id": f"killer_perk_{p_idx:03d}",
            "title": f"살인마 퍽 - {p_name} (전승자: {inheritor})",
            "source": "나무위키 - DEAD BY DAYLIGHT/기술/살인마",
            "content": content.strip(),
        })

    return rag_docs


# ==========================================
# 4. 메인 실행 진입점
# ==========================================

def main():
    with sync_playwright() as p:
        browser, _ = create_browser_context(p)

        # 1. 살인마 퍽 수집
        perks = collect_killer_perks(browser)

        # 2. 살인마 상세 정보 수집
        killers = collect_killers(browser)

        browser.close()

    # 3. app.py 호환 리스트 포맷으로 변환 후 data/crawl_data.json 저장
    rag_documents = build_rag_documents_for_app(killers, perks)
    save_json(rag_documents, OUTPUT_PATH)

    print("\n" + "=" * 60)
    print(f"🎉 전체 수집 및 RAG 문서 변환 완료: {OUTPUT_PATH}")
    print(f"   - 원본 데이터: 살인마 {len(killers)}명 / 살인마 퍽 {len(perks)}개")
    print(f"   - 생성된 RAG 문서 수: {len(rag_documents)}개")


if __name__ == "__main__":
    main()