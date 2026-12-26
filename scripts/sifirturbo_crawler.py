#!/usr/bin/env python3
import json, re, time, hashlib, argparse, concurrent.futures, threading, unicodedata
from pathlib import Path
from urllib.parse import urljoin, urlparse, unquote
import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

BASE = "https://www.sifirturbo.com"
ROOT = BASE + "/sifir-turbo"
HEADERS = {"User-Agent": "OtoTurboCatalogResearch/1.0 (+https://ototurbo.com.tr; technical catalog indexing)", "Accept-Language": "tr-TR,tr;q=0.9,en;q=0.7"}
THREAD = threading.local()
LOCK = threading.Lock()

def session():
    if not hasattr(THREAD, "session"):
        s = requests.Session()
        s.headers.update(HEADERS)
        retry = Retry(total=4, backoff_factor=1.0, status_forcelist=[429,500,502,503,504], allowed_methods=["GET"])
        s.mount("https://", HTTPAdapter(max_retries=retry, pool_connections=8, pool_maxsize=8))
        THREAD.session = s
    return THREAD.session

def get(url):
    r = session().get(url, timeout=18)
    r.raise_for_status()
    return r.text

def norm_url(href):
    if not href: return ""
    u = urljoin(BASE, href.strip())
    p = urlparse(u)
    if p.netloc.lower() not in ("www.sifirturbo.com", "sifirturbo.com"): return ""
    if p.scheme != "https": u = u.replace("http://", "https://", 1)
    return u.split("#")[0]

def parse_xml_urls(xml_url, seen=None):
    seen = seen or set()
    found = set()
    try:
        soup = BeautifulSoup(get(xml_url), "xml")
        for loc in soup.find_all("loc"):
            u = loc.get_text(strip=True)
            if not u: continue
            if u.lower().endswith(".xml") and u not in seen:
                seen.add(u)
                found |= parse_xml_urls(u, seen)
            else:
                found.add(u)
    except Exception as e:
        print("Sitemap error", xml_url, str(e)[:180])
    return found

def is_product_url(url):
    p = urlparse(url)
    path = unquote(p.path).strip("/")
    if not path or "/" in path: return False
    low = path.lower()
    excluded = ["sifir-turbo", "yenilenmis-turbo", "wastegate", "egzoz-salyangozu", "iletisim", "hakkimizda", "gizlilik", "uyelik", "sepet", "hesabim", "blog", "yardim"]
    if any(x in low for x in excluded): return False
    return len(path) >= 24 and "-" in path

def listing_product_urls(html):
    soup = BeautifulSoup(html, "html.parser")
    out = set()
    for a in soup.select("a[href]"):
        href = norm_url(a.get("href"))
        txt = a.get_text(" ", strip=True)
        if href and is_product_url(href) and (len(txt) >= 12 or len(urlparse(href).path) >= 35):
            out.add(href)
    return out

def discover_urls():
    urls = set()
    sitemap_products = set()
    sitemap_seen = set()
    try:
        index = BeautifulSoup(get(BASE + "/sitemap.xml"), "xml")
        product_maps = [loc.get_text(strip=True) for loc in index.find_all("loc") if "urunler" in urlparse(loc.get_text(strip=True)).path.lower()]
        for sm in product_maps:
            sitemap_products |= {u for u in parse_xml_urls(sm, sitemap_seen) if is_product_url(u)}
    except Exception as e:
        print("Sitemap index error:", str(e)[:180])
    print("Product sitemap candidates:", len(sitemap_products))

    listing_pages = {ROOT}
    page_urls = set()
    visited = set()
    try:
        html = get(ROOT)
        visited.add(ROOT)
        page_urls |= listing_product_urls(html)
    except Exception as e:
        print("Main listing error:", str(e)[:180])
    time.sleep(0.15)
    all_products = sitemap_products | page_urls
    print("Listing pages visited:", len(visited), "listing product candidates:", len(page_urls), "combined:", len(all_products))
    return sorted(all_products), len(visited), len(sitemap_products), len(page_urls)

def clean_lines(soup):
    return [re.sub(r"\s+", " ", x).strip() for x in soup.get_text("\n", strip=True).splitlines() if x.strip()]

def after_heading(lines, start_patterns, stop_patterns):
    start = None
    for i, line in enumerate(lines):
        if any(re.search(p, line, re.I) for p in start_patterns):
            start = i + 1
            break
    if start is None: return ""
    end = len(lines)
    for i in range(start, len(lines)):
        if any(re.search(p, lines[i], re.I) for p in stop_patterns):
            end = i
            break
    return " ".join(lines[start:end]).strip()

def value_after(lines, pattern):
    for i, line in enumerate(lines):
        m = re.search(r"(?:" + pattern + r")\s*[:：|]\s*(.*)", line, re.I)
        if m and m.group(1).strip(): return m.group(1).strip()
        if re.search(pattern + r"\s*$", line, re.I) and i + 1 < len(lines): return lines[i+1].strip()
    return ""

def parse_product(url):
    html = get(url)
    soup = BeautifulSoup(html, "html.parser")
    lines = clean_lines(soup)
    h1 = soup.find("h1")
    if h1:
        h1copy = BeautifulSoup(str(h1), "html.parser").find("h1")
        for link in h1copy.find_all("a"): link.decompose()
        title_raw = h1copy.get_text(" ", strip=True)
    else:
        title_raw = soup.title.get_text(" ", strip=True) if soup.title else ""
    title = re.sub(r"\s+", " ", title_raw).strip()
    if not title or len(title) < 8:
        raise ValueError("Ürün başlığı bulunamadı")
    full = "\n".join(lines)
    product_type = value_after(lines, r"Ürün tipi|Ürün Türü") or ""
    product_code = value_after(lines, r"Stok\s*/\s*ürün kodu|Stok\s*/\s*Kaynak Kodu|Stok kodu|Kaynak Ürün Kodu|Ürün kodu")
    if product_code.upper().strip().startswith("PT"):
        return {"_excluded": True}, {"url": url, "title": title, "productCode": product_code, "reason": "Pak Turbo PT-prefixed product code excluded"}
    vehicle = value_after(lines, r"Araç\s*/\s*Uygulama|Uyumlu Uygulama|Uyumlu araç|Araç uygulaması")
    # Motor field must contain technical engine data, never contact or sales text.
    engine = value_after(lines, r"Motor\s*/\s*Güç\s*Bilgisi|Motor bilgisi|Motor kodu|Motor")
    if re.search(r"(?i)\b(?:ara|telefon|iletişim|hemen ara|teknik bilgiler|motor bilgisi)\b|(?:\+?90|0)\s*\d{3}\s*\d{3}\s*\d{2}\s*\d{2}", engine or "") or len(engine or "") > 70:
        engine = ""
    engine_source = " ".join([title, vehicle, engine])
    engine_patterns = [
        r"\b\d{1,2}(?:[.,]\d{1,2})?\s*(?:L|LD|T|TB|TBI|TDCI|TDI|DCI|CRDI|CDI|D-4D|D4D|JTD|JTDM|MJET|MULTIJET|HDI|BLUEHDI|TSI|TFSI|TCE|TD|D|ECOBOOST)(?:\s*[-/]?\s*\d{2,3}(?:\s*[-/]\s*\d{2,3})?\s*(?:HP|PS|BG))?\b",
        r"\b\d{1,2}(?:[.,]\d{1,2})?\s+\d{2,3}(?:\s*[-/]\s*\d{2,3})?\s*(?:HP|PS|BG)\b",
        r"\b\d{2,3}(?:\s*[-/]\s*\d{2,3})?\s*(?:HP|PS|BG)\b",
        r"\b\d{1,2}[.,]\d{1,2}\s*(?:DİZEL|DIZEL|DIESEL)\b",
        r"\b\d{1,2}[.,]\d{1,2}\b(?=\s*(?:KOMPLE|ORJ|ORİJ|TURBO|CHRA|EGZOZ|SALYANGOZ|$))"
    ]
    engine_match = None
    for pattern in engine_patterns:
        engine_match = re.search(pattern, engine_source, re.I)
        if engine_match: break
    if engine_match and (not engine or len(engine) > 70):
        engine = re.sub(r"\s+", " ", engine_match.group(0)).strip()
    refs_text = after_heading(lines, [r"OEM ve Üretici Referans Numaraları", r"Kaynak Kayıttaki Referans Numaraları", r"Uyumlu Referans Numaraları", r"OEM Referans Numaraları", r"Referans Numaraları"], [r"Ürün Açıklaması", r"Sipariş Öncesi", r"Montaj Öncesi Kontrol", r"Ürün Etiketleri", r"Ürünün Tüm Özellikleri", r"Benzer Ürünler"])
    refs = []
    for token in re.findall(r"[A-Z0-9][A-Z0-9./_-]{2,}", refs_text.upper()):
        if re.search(r"\d", token) and token not in refs: refs.append(token)
    # Primary reference can be explicitly listed, or included at the end of the product title.
    main_ref = value_after(lines, r"Ana Referans|Turbo Numarası|Turbo Referansı")
    code_match = re.search(r"(?:–|-)\s*([A-Z0-9][A-Z0-9./_-]{2,})\s*$", title.upper())
    if not code_match:
        code_match = re.search(r"\(([A-Z0-9][A-Z0-9./_-]{2,})\)\s*$", title.upper())
    candidate_code = code_match.group(1) if code_match else ""
    # A bare year/horsepower value is not a turbo reference code.
    if candidate_code and (candidate_code.isdigit() or re.fullmatch(r"(?:19|20)\d{2}(?:[-/]\d{2,4})?", candidate_code)):
        candidate_code = ""
    turbo_code = candidate_code or main_ref or (refs[0] if refs else "")
    reference_codes = list(refs)
    if turbo_code and turbo_code not in reference_codes: reference_codes.insert(0, turbo_code)
    features = after_heading(lines, [r"Ürün Açıklaması", r"Teknik Özellikler", r"Ürün Özellikleri", r"Teknik Bilgiler"], [r"Sipariş Öncesi", r"Montaj Öncesi Kontrol", r"Benzer Ürünler", r"Ürün Değerlendirmeleri", r"Ürün Etiketleri"])
    # Category/type is derived from explicit product type first, then page taxonomy/title.
    low = unicodedata.normalize("NFKD", product_type + " " + title)
    low = "".join(ch for ch in low if not unicodedata.combining(ch)).lower()
    if "wastegate" in low or "aktüatör" in low or "actuator" in low:
        category, subcategory = "Turbo Parçaları", "Wastegate ve Aktüatör"
    elif "salyangoz" in low or "manifold" in low:
        category, subcategory = "Turbo Parçaları", "Egzoz Salyangozu ve Manifold"
    elif "chra" in low or "kartuş" in low or "kartus" in low:
        category, subcategory = "Turbo Parçaları", "CHRA / Kartuş"
    elif "yenilenmiş" in low or "revizyon" in low:
        category, subcategory = "Yenilenmiş Turbo", "Komple Turbo"
    else:
        category, subcategory = "Sıfır Turbo", (product_type.title() if product_type else "Komple Turbo")
    # Extract a manufacturer only when a recognized turbo maker is explicitly present in the reference section.
    turbo_maker = ""
    maker_names = ["GARRETT","BORGWARNER","IHI","MHI","MITSUBISHI","HOLSET","KKK","SCHWITZER","HITACHI","TOYOTA","HONEYWELL"]
    for line in lines:
        if "|" in line:
            left = line.split("|",1)[0].strip().upper()
            if left in maker_names:
                turbo_maker = left.title()
                break
    # Vehicle brand/model: use explicit fitment when available; do not infer an OEM manufacturer as car brand.
    brand = ""
    def fold_text(value):
        value = unicodedata.normalize("NFKD", value or "")
        value = "".join(ch for ch in value if not unicodedata.combining(ch))
        return value.upper().replace("İ", "I").replace("ı", "I")
    brand_field = value_after(lines, r"Marka|Araç Markası")
    brand_names = ["MERCEDES-BENZ","MERCEDES","VOLKSWAGEN","VW","LAND ROVER","ALFA ROMEO","SSANGYONG","RENAULT TRUCKS","RENAULT","CITROEN","PEUGEOT","CHEVROLET","CHRYSLER","MITSUBISHI","MASERATI","PORSCHE","VOLVO","TOYOTA","HYUNDAI","HONDA","NISSAN","SKODA","SEAT","AUDI","BMW","FIAT","FORD","OPEL","IVECO","ISUZU","MAN","SCANIA","DAF","KIA","JEEP","SUZUKI","MAZDA","SUBARU","TATA","BMC","TEMSA","OTOKAR","CHERY","CUPRA","MG","DS","SMART","MINI","SAAB","ROVER","PROTON","INFINITI","GMC","HUMMER","YANMAR","PERKINS","CATERPILLAR","CAT","CUMMINS","DODGE","DACIA","CNH","DEUTZ","CASE IH","JOHN DEERE","NEW HOLLAND","TUMOSAN","FATIH","FORD OTOSAN","KOMATSU","MACK","FREIGHTLINER","HITACHI","LANCIA","VAUXHALL","JAGUAR","MASSEY FERGUSON","MASSEY"]
    brand_aliases = {"VW": "Volkswagen", "MASSEY": "Massey Ferguson"}
    brand_fold = fold_text(brand_field)
    for b in sorted(brand_names, key=len, reverse=True):
        if brand_fold and brand_fold == fold_text(b):
            brand = brand_aliases.get(b, b.title())
            break
    probe = fold_text(brand_field + " " + vehicle + " " + title)
    def has_brand_token(text, candidate):
        # Match complete brand tokens only; avoid false positives such as MAN in MANIFOLDU.
        pattern = r"(?<![A-Z0-9])" + re.escape(fold_text(candidate)) + r"(?![A-Z0-9])"
        return bool(re.search(pattern, text))
    if not brand:
        for b in sorted(brand_names, key=len, reverse=True):
            if has_brand_token(probe, b):
                brand = brand_aliases.get(b, b.title())
                break
    if brand and vehicle:
        prefixes = [brand]
        if brand == "Volkswagen": prefixes.append("VW")
        if brand == "Massey Ferguson": prefixes.append("Massey")
        for prefix in prefixes:
            if fold_text(vehicle).startswith(fold_text(prefix)):
                vehicle = vehicle[len(prefix):].strip(" -–/,")
                break
    # Strip product-condition and part names from vehicle fitment labels.
    vehicle = re.sub(r"\\b(?:EGZOZ|SALYANGOZ(?:U)?|MAN[Iİ]FOLDU?|CHRA|KARTU[SŞ]|WASTEGATE|AKTUATOR|ACTUATOR|KOMPLE\\s+TURBO|TURBO[SŞ]ARJ|TURBO|ORJ[Iİ]NAL|YEN[Iİ]LENM[Iİ]Ş|REV[Iİ]ZYONLU|ALT\\s*KASA|ALTKASA|ÇİFT)\\b", " ", vehicle, flags=re.I)
    vehicle = re.sub(r"\\s+", " ", vehicle).strip(" -–/,")
    # Reject generic product-part labels accidentally parsed as vehicle applications.
    generic_vehicle = {"EGZOZ", "EGZOZ SALYANGOZ", "SALYANGOZ", "MANIFOLD", "MANİFOLD", "TURBO", "KOMPLE TURBO", "CHRA", "KARTUS", "KARTUŞ", "WASTEGATE", "AKTUATOR", "ACTUATOR", "ELEKTRONIK DISLISI", "ELEKTRONIK ACTUATOR DISLISI"}
    if fold_text(vehicle).strip(" -–/,") in {fold_text(x) for x in generic_vehicle}:
        vehicle = ""
    if fold_text(title).startswith("VW / SKODA / SEAT / AUDI"):
        vehicle = ""
        brand = "Volkswagen / Skoda / Seat / Audi"
    if not vehicle:
        vehicle = title
        if brand:
            vehicle_fold = fold_text(vehicle)
            brand_fold = fold_text(brand)
            if vehicle_fold.startswith(brand_fold):
                vehicle = vehicle[len(brand):].strip(" -–")
        vehicle = re.sub(r"\s*[–-]\s*[A-Z0-9][A-Z0-9./_-]{2,}\s*$", "", vehicle, flags=re.I)
        vehicle = re.sub(r"\([^)]*\)\s*$", "", vehicle).strip()
        if engine_match:
            vehicle = vehicle.replace(engine_match.group(0), " ")
        vehicle = re.sub(r"\b\d{2,3}\s*(?:HP|PS|BG)\b", " ", vehicle, flags=re.I)
        vehicle = re.sub(r"\b(?:KOMPLE\s+)?TURBO(?:ŞARJ)?\b|\bSALYANGOZ(?:U)?\b|\bEGZOZ\s+MANİFOLDU\b|\bMANİFOLDU\b", " ", vehicle, flags=re.I)
        vehicle = re.sub(r"\s+", " ", vehicle).strip(" -–/,")
    # Technical details are factual; generic sales boilerplate and all pricing/stock availability are excluded.
    technical = features
    if not technical:
        technical = "Ürün tipi: " + (product_type or subcategory)
        if engine: technical += ". Motor: " + engine
        if reference_codes: technical += ". Referans numaraları: " + ", ".join(reference_codes)
    description_parts = []
    description_parts.append(title)
    if product_type: description_parts.append("Ürün tipi: " + product_type)
    if vehicle: description_parts.append("Uyumlu araç: " + vehicle)
    if engine: description_parts.append("Motor: " + engine)
    if product_code: description_parts.append("Ürün kodu: " + product_code)
    if main_ref: description_parts.append("Ana referans: " + main_ref)
    if reference_codes: description_parts.append("Turbo / üretici referansları: " + ", ".join(reference_codes))
    if refs: description_parts.append("OEM / üretici referansları (kaynakta ayrımı belirtilmemiş): " + ", ".join(refs))
    if technical: description_parts.append("Teknik bilgiler: " + technical)
    description = ". ".join(x.rstrip(". ") for x in description_parts if x)
    slug_base = re.sub(r"[^a-z0-9]+", "-", title.lower().replace("ı","i").replace("ş","s").replace("ğ","g").replace("ü","u").replace("ö","o").replace("ç","c")).strip("-")
    slug = slug_base[:110].strip("-")
    if not slug: slug = hashlib.sha1(url.encode()).hexdigest()[:16]
    return {
        "slug": slug, "title": title, "vehicleBrand": brand, "vehicleModel": vehicle,
        "engine": engine, "turboBrand": turbo_maker, "turboCode": turbo_code,
        "image": "assets/temsiliturbo.svg", "imageAlt": "Temsili turboşarj görseli",
        "shortDescription": (vehicle + " " + (engine + " " if engine else "") + "uygulaması için " + (product_type.lower() if product_type else subcategory.lower()) + ". Temsili görseldir.")[:220],
        "description": description + " Görsel temsilidir; gerçek ürün görseli değildir.",
        "seoTitle": (title + " | OtoTurbo.com.tr")[:65],
        "metaDescription": (title + " için turbo kodu, OEM referansları ve araç/motor uyumluluk bilgileri. Görsel temsilidir.")[:155],
        "keywords": list(dict.fromkeys([x for x in [title.lower(), (brand + " turbo").strip().lower(), turbo_code.lower() if turbo_code else ""] if x])),
        "seoContent": description + "\n\nBu sayfadaki ürün görseli temsilidir. Sipariş öncesinde araç motor kodu ve mevcut turbo üzerindeki referans numarası karşılaştırılmalıdır.",
        "compatibility": [vehicle + (" — " + engine if engine else "")] if vehicle else [],
        "visible": True, "category": category, "subCategory": subcategory,
        "productCode": product_code, "mainReference": main_ref, "referenceCodes": reference_codes, "oemNumbers": refs,
        "referenceClassification": "Kaynakta OEM ve turbo üreticisi referansları ayrı sınıflandırılmamış" if refs else "",
        "technicalFeatures": technical
    }, {"url": url, "title": title, "productCode": product_code, "oemCount": len(refs), "category": category, "subCategory": subcategory}

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=12)
    args = ap.parse_args()
    urls, listing_count, sitemap_count, listing_count_products = discover_urls()
    products, errors, excluded = [], [], []
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1,args.workers)) as ex:
        futures = {ex.submit(parse_product,u):u for u in urls}
        done = 0
        for fut in concurrent.futures.as_completed(futures):
            url = futures[fut]
            done += 1
            try:
                p, log = fut.result()
                if p.get("_excluded"):
                    log["status"] = "excluded"
                    excluded.append(log)
                else:
                    products.append(p)
                    log["status"] = "ok"
            except Exception as e:
                log = {"sourcePageId":hashlib.sha1(url.encode()).hexdigest()[:12], "status":"error", "error":str(e)[:350]}
                errors.append(log)
            if done % 100 == 0:
                print("Detail pages:", done, "/", len(urls))
            with LOCK:
                pass
    # Deduplicate exact vehicle+part identity, preserving different vehicle applications.
    dedup, seen = [], set()
    duplicates = []
    for p in sorted(products, key=lambda x:(x["title"], x["slug"])):
        key = "|".join([p.get("title","").upper(), p.get("vehicleBrand","").upper(), p.get("vehicleModel","").upper(), p.get("engine","").upper(), p.get("turboCode","").upper(), p.get("productCode","").upper(), p.get("subCategory","").upper()])
        if key in seen:
            duplicates.append(p["title"])
            continue
        seen.add(key)
        dedup.append(p)
    # Ensure generated product URLs are unique when source titles collide.
    slug_seen = set()
    for p in dedup:
        base_slug = p["slug"]
        if base_slug in slug_seen:
            identity = "|".join([p.get("vehicleBrand",""), p.get("vehicleModel",""), p.get("engine",""), p.get("turboCode",""), p.get("productCode","")])
            suffix = hashlib.sha1(identity.encode("utf-8")).hexdigest()[:8]
            p["slug"] = base_slug[:100].rstrip("-") + "-" + suffix
            counter = 2
            while p["slug"] in slug_seen:
                p["slug"] = base_slug[:96].rstrip("-") + "-" + suffix + "-" + str(counter)
                counter += 1
        slug_seen.add(p["slug"])
    missing_oem = [{"title":p["title"],"turboCode":p["turboCode"],"vehicle":p["vehicleModel"]} for p in dedup if not p.get("oemNumbers")]
    report = {
        "target": ROOT, "listingPagesScanned": listing_count, "sitemapProductUrls": sitemap_count,
        "listingProductUrls": listing_count_products, "uniqueProductUrls": len(urls),
        "detailPagesSucceeded": len(products), "detailPagesFailed": len(errors),
        "deduplicatedProducts": len(dedup), "duplicateRecordsSkipped": len(duplicates),
        "missingOEMCount": len(missing_oem), "excludedPakTurboPTCount": len(excluded), "excludedPakTurboPT": excluded, "errors": errors, "missingOEM": missing_oem,
        "note": "Source photos, image URLs, prices, stock levels and sales text were not imported. Descriptions are generated from technical facts."
    }
    Path("data").mkdir(exist_ok=True)
    Path("data/sifirturbo-import.json").write_text(json.dumps(dedup,ensure_ascii=False,indent=2),encoding="utf-8")
    Path("data/sifirturbo-crawl-report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
    print(json.dumps({k:v for k,v in report.items() if k not in ("errors","missingOEM")},ensure_ascii=False,indent=2))

if __name__ == "__main__":
    main()
