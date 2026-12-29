"""Deterministyczne reguły UX/conversion oparte na już sparsowanym HTML/DOM."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Sequence
from urllib.parse import urljoin, urlsplit

from audyt_stron.core.audit.models import IssueScope, RuleStatus, Severity
from audyt_stron.core.html.model import Element, HtmlDocument, normalize_space
from audyt_stron.core.seo.page_type import PageType, classify_page, schema_types
from audyt_stron.core.text import plural_pl
from audyt_stron.core.ux.models import (
    Confidence,
    ConversionFacts,
    CtaFact,
    FormFact,
    ManualReview,
    PageUxAudit,
    UxCategory,
    UxEvidence,
    UxFacts,
    UxFinding,
    UxOccurrence,
    UxSource,
)

CTA_TEXTS: tuple[str, ...] = (
    "skontaktuj się",
    "zadzwoń",
    "napisz",
    "umów wizytę",
    "umów się",
    "poproś o wycenę",
    "zapytaj o ofertę",
    "kup",
    "kup teraz",
    "dodaj do koszyka",
    "zarezerwuj",
    "sprawdź ofertę",
    "dowiedz się więcej",
)
CTA_HREF_TERMS = ("kontakt", "contact", "rezerw", "booking", "koszyk", "cart", "checkout")
CONTACT_TERMS = ("kontakt", "contact", "zadzwoń", "napisz", "wycena", "zapytaj")
OFFER_TERMS = ("oferta", "usługi", "services", "produkty", "shop", "sklep")
SOCIAL_HOSTS = ("facebook.com", "instagram.com", "linkedin.com", "youtube.com", "tiktok.com")
TRUST_TERMS: tuple[tuple[str, str], ...] = (
    ("opin", "opinie"),
    ("referenc", "referencje"),
    ("case study", "case study"),
    ("portfolio", "portfolio"),
    ("certyfikat", "certyfikaty"),
    ("nagrod", "nagrody"),
    ("partner", "partnerzy"),
    ("klienci", "logotypy klientów"),
    ("lat doświadczenia", "lata doświadczenia"),
    ("realizac", "realizacje"),
    ("zespół", "zespół"),
)
PHONE_RE = re.compile(r"(?<!\d)(?:\+?48[\s.-]?)?(?:\d[\s.-]?){9}(?!\d)")
# E-mail i cena: dopasowanie zaczyna się tylko na początku ciągu znaków (lookbehind), a długości
# są ograniczone – bez tego długie ciągi bez spacji (np. 100 tys. cyfr albo liter) wymagały
# kwadratowej liczby prób. Wzorzec e-maila jest taki sam jak w regule treści (Etap 6).
EMAIL_RE = re.compile(
    r"(?<![\w.+-])[\w.+-]{1,64}@[\w-]{1,63}(?:\.[\w-]{1,63}){0,8}\.[A-Za-z]{2,24}"
)
NIP_RE = re.compile(r"\bNIP\s*[:\-]?\s*(?:\d[ -]?){10}\b", re.I)
KRS_RE = re.compile(r"\bKRS\s*[:\-]?\s*\d{10}\b", re.I)
PRICE_RE = re.compile(r"(?<![\d.,])\d[\d\s.,]{0,24}\s?(?:zł|PLN|€|EUR|\$)", re.I)
HOURS_RE = re.compile(r"(?:godziny otwarcia|pon(?:iedziałek)?\s*[-–]|pn\s*[-–]\s*pt)", re.I)
ADDRESS_RE = re.compile(r"\b(?:ul\.|aleja|al\.|plac|pl\.)\s+[\wąćęłńóśźż .-]{1,100}\s+\d", re.I)


def _text(element: Element) -> str:
    return normalize_space(element.text(include_alt=True))


def _location(element: Element) -> str:
    tags = {node.tag for node in element.ancestors()}
    classes = " ".join(node.attr("class").lower() for node in element.ancestors())
    if "footer" in tags or "footer" in classes:
        return "footer"
    if "header" in tags or "nav" in tags:
        return "header"
    if "main" in tags:
        return "main"
    return "body"


def _selector(element: Element, index: int | None = None) -> str:
    if element.attr("id"):
        return f"#{element.attr('id')}"
    classes = [part for part in element.attr("class").split() if part]
    if classes:
        return element.tag + "." + ".".join(classes[:2])
    return f"{element.tag}:nth-of-type({index + 1})" if index is not None else element.tag


def _occurrence(element: Element, note: str = "", index: int | None = None) -> UxOccurrence:
    return UxOccurrence(
        element=element.tag,
        snippet=element.snippet(),
        selector=_selector(element, index),
        line=element.line or None,
        note=note,
    )


def _finding(
    url: str,
    rule_id: str,
    category: UxCategory,
    title: str,
    description: str,
    recommendation: str,
    *,
    status: RuleStatus = RuleStatus.WARNING,
    severity: Severity = Severity.MEDIUM,
    confidence: Confidence = Confidence.HIGH,
    source: UxSource = UxSource.HTML,
    occurrences: Sequence[UxOccurrence] = (),
    subcategory: str = "",
) -> UxFinding:
    evidence = tuple(
        UxEvidence(
            url,
            occurrence.note or title,
            occurrence.element,
            occurrence.snippet,
            occurrence.selector,
            occurrence.line,
            occurrence.extra,
        )
        for occurrence in occurrences
    )
    if not evidence:
        evidence = (UxEvidence(url, title),)
    return UxFinding(
        rule_id,
        category,
        subcategory or category.label,
        title,
        description,
        severity,
        status,
        (url,),
        tuple(occurrences),
        evidence,
        recommendation,
        IssueScope.PAGE,
        source,
        confidence,
    )


def _extract_ctas(document: HtmlDocument, url: str) -> tuple[CtaFact, ...]:
    candidates = document.find_all("a", "button", "input")
    result: list[CtaFact] = []
    for element in candidates:
        role = element.attr("role").lower()
        input_type = element.attr("type").lower()
        text = _text(element) or element.attr("value") or element.attr("aria-label")
        href = element.attr("href")
        lowered = text.casefold()
        class_text = (element.attr("class") + " " + element.attr("id")).casefold()
        action = (
            element.tag == "button"
            or role == "button"
            or (element.tag == "input" and input_type in {"submit", "button", "image"})
            or href.lower().startswith(("tel:", "mailto:"))
            or any(term in lowered for term in CTA_TEXTS)
            or any(term in href.casefold() for term in CTA_HREF_TERMS)
            or (element.tag == "a" and any(term in class_text for term in ("btn", "button", "cta")))
        )
        if not action:
            continue
        kind = "link"
        if href.lower().startswith("tel:"):
            kind = "tel"
        elif href.lower().startswith("mailto:"):
            kind = "mailto"
        elif element.tag in {"button", "input"} or role == "button":
            kind = "button"
        result.append(
            CtaFact(
                text,
                urljoin(url, href) if href else "",
                kind,
                _location(element),
                element.snippet(),
                element.line or None,
            )
        )
    return tuple(result)


def _labelled(field: Element, document: HtmlDocument) -> bool:
    if field.attr("aria-label") or field.attr("aria-labelledby"):
        return True
    field_id = field.attr("id")
    if field_id and any(label.attr("for") == field_id for label in document.find_all("label")):
        return True
    return field.find_ancestor("label") is not None


def _extract_forms(document: HtmlDocument) -> tuple[FormFact, ...]:
    forms = document.find_all("form")
    result = []
    for index, form in enumerate(forms):
        fields = [node for node in form.iter() if node.tag in {"input", "textarea", "select"}]
        usable = [
            f
            for f in fields
            if f.attr("type").lower() not in {"hidden", "submit", "button", "reset", "image"}
        ]
        submit = any(
            node.tag == "button"
            or (node.tag == "input" and node.attr("type").lower() in {"submit", "image"})
            for node in form.iter()
        )
        labels_missing = sum(not _labelled(field, document) for field in usable)
        autocomplete_missing = sum(
            not field.attr("autocomplete")
            and any(
                term in (field.attr("name") + " " + field.attr("id")).casefold()
                for term in ("name", "email", "mail", "phone", "tel", "address", "postal")
            )
            for field in usable
        )
        wrong_email = sum(
            "mail" in (field.attr("name") + field.attr("id")).casefold()
            and field.attr("type").lower() not in {"email", "hidden"}
            for field in usable
        )
        wrong_phone = sum(
            any(
                term in (field.attr("name") + field.attr("id")).casefold()
                for term in ("phone", "telefon", "tel")
            )
            and field.attr("type").lower() not in {"tel", "hidden"}
            for field in usable
        )
        checkboxes = [field for field in fields if field.attr("type").lower() == "checkbox"]
        consents = 0
        for field in checkboxes:
            label = field.find_ancestor("label")
            consent_text = _text(label) if label is not None else field.attr("name")
            if any(
                term in consent_text.casefold() for term in ("zgod", "privacy", "regulamin", "rodo")
            ):
                consents += 1
        long_text = sum(
            len(_text(node)) > 500 for node in form.iter() if node.tag in {"label", "p", "div"}
        )
        required = sum(
            field.has("required") or field.attr("aria-required").lower() == "true"
            for field in usable
        )
        result.append(
            FormFact(
                _selector(form, index),
                len(usable),
                required,
                len(usable) - required,
                labels_missing,
                submit,
                len(checkboxes),
                consents,
                sum(f.tag == "textarea" for f in fields),
                sum(f.tag == "select" for f in fields),
                autocomplete_missing,
                wrong_email,
                wrong_phone,
                long_text,
                not required
                or any(
                    term in _text(form).casefold()
                    for term in ("pola wymagane", "pole wymagane", "* wymag")
                ),
                form.snippet(),
            )
        )
    return tuple(result)


def _manual(url: str, category: UxCategory, key: str, title: str, description: str) -> ManualReview:
    return ManualReview(
        f"ux.manual.{key}",
        category,
        "Wymaga ręcznej weryfikacji",
        title,
        description,
        Severity.LOW,
        RuleStatus.UNVERIFIABLE,
        (url,),
        (),
        (UxEvidence(url, "Wymaga ręcznej weryfikacji"),),
        "Oceń element w kontekście celu strony, odbiorcy i pełnej ścieżki użytkownika.",
        IssueScope.PAGE,
        UxSource.COMBINED,
    )


def analyze_page(document: HtmlDocument, url: str) -> PageUxAudit:
    """Analizuje stronę bez sieci i bez ponownego renderowania."""
    visible = document.visible_text()
    lower = visible.casefold()
    scan_text = visible[:200_000]
    scan_lower = lower[:200_000]
    guess = classify_page(url, document)
    ctas = _extract_ctas(document, url)
    forms = _extract_forms(document)
    links = document.find_all("a")
    hrefs = [element.attr("href") for element in links]
    phone_numbers = tuple(
        dict.fromkeys(normalize_space(m.group()) for m in PHONE_RE.finditer(scan_text))
    )
    emails = (
        tuple(dict.fromkeys(m.group() for m in EMAIL_RE.finditer(scan_text)))
        if "@" in scan_text
        else ()
    )
    tel_links = tuple(h for h in hrefs if h.lower().startswith("tel:"))
    mailto_links = tuple(h for h in hrefs if h.lower().startswith("mailto:"))
    social = tuple(
        dict.fromkeys(host for href in hrefs for host in SOCIAL_HOSTS if host in href.lower())
    )
    navs = document.find_all("nav")
    nav_links = [node for nav in navs for node in nav.iter() if node.tag == "a"]
    nav_labels = [normalize_space(_text(node)).casefold() for node in nav_links if _text(node)]
    duplicate_nav = sum(count - 1 for count in Counter(nav_labels).values() if count > 1)
    footer_links = sum(1 for link in links if _location(link) == "footer")
    has_contact_link = any(
        any(term in (_text(a) + " " + a.attr("href")).casefold() for term in CONTACT_TERMS)
        for a in links
    )
    has_offer_link = any(
        any(term in (_text(a) + " " + a.attr("href")).casefold() for term in OFFER_TERMS)
        for a in nav_links
    )
    contact_elements = [
        element
        for element in links
        if any(
            term in (_text(element) + " " + element.attr("href")).casefold()
            for term in CONTACT_TERMS
        )
        or element.attr("href").lower().startswith(("tel:", "mailto:"))
    ]
    schema = {item.casefold() for item in schema_types(document)}
    is_local = any(
        "localbusiness" in item or item in {"organization", "professionalservice"}
        for item in schema
    ) or (
        bool(phone_numbers or tel_links)
        and bool(ADDRESS_RE.search(scan_text) or HOURS_RE.search(scan_text))
    )
    trust = tuple(label for term, label in TRUST_TERMS if term in lower)
    has_company = bool(
        NIP_RE.search(scan_text)
        or KRS_RE.search(scan_text)
        or "sp. z o.o" in scan_lower
        or "s.a." in scan_lower
    )
    page_type = guess.page_type.value
    ecommerce = (
        guess.page_type in {PageType.PRODUCT, PageType.CATEGORY}
        or any("product" in item for item in schema)
        or any(term in lower for term in ("dodaj do koszyka", "checkout", "koszyk"))
    )
    has_price = bool(PRICE_RE.search(scan_text))
    has_cart_action = any(
        "koszyk" in cta.text.casefold() or "cart" in cta.href.casefold() for cta in ctas
    )
    has_breadcrumb = any(
        "breadcrumb" in (node.attr("class") + " " + node.attr("aria-label")).casefold()
        for node in document.elements
    )
    ux = UxFacts(
        url=url,
        h1_count=len(document.find_all("h1")),
        nav_count=len(navs),
        nav_items=len(nav_links),
        nav_targets=tuple(urljoin(url, a.attr("href")) for a in nav_links if a.attr("href")),
        duplicate_nav_items=duplicate_nav,
        has_home_link=any(
            a.attr("href")
            in {"/", urlsplit(url).scheme + "://" + urlsplit(url).netloc, "index.html"}
            or _text(a).casefold() in {"home", "strona główna"}
            for a in nav_links
        ),
        has_logo_link=any(
            a.find_ancestor("header") is not None and any(n.tag == "img" for n in a.iter())
            for a in links
        ),
        has_breadcrumb=has_breadcrumb,
        has_mobile_menu_hint=any(
            any(
                term in (node.attr("class") + " " + node.attr("aria-label")).casefold()
                for term in ("hamburger", "menu-toggle", "mobile-menu", "otwórz menu")
            )
            for node in document.elements
        ),
        footer_links=footer_links,
        has_main=document.has_tag("main"),
        long_paragraphs=sum(len(_text(p)) > 500 for p in document.find_all("p")),
        trust_signals=trust,
        is_local_business=is_local,
        page_type=page_type,
    )
    conversion = ConversionFacts(
        url=url,
        ctas=ctas,
        forms=forms,
        phone_numbers=phone_numbers,
        emails=emails,
        tel_links=tel_links,
        mailto_links=mailto_links,
        has_address=bool(ADDRESS_RE.search(scan_text)),
        has_hours=bool(HOURS_RE.search(scan_text)),
        has_map=any("google.com/maps" in h.lower() or "openstreetmap" in h.lower() for h in hrefs)
        or any("map" in node.attr("src").lower() for node in document.find_all("iframe")),
        has_service_area=any(
            term in scan_lower
            for term in ("obszar działania", "działamy w", "dojeżdżamy do", "obsługujemy")
        ),
        has_contact_link=has_contact_link,
        contact_in_footer=any(_location(element) == "footer" for element in contact_elements),
        contact_on_home=guess.page_type is PageType.HOME and bool(contact_elements or forms),
        has_company_data=has_company,
        has_nip=bool(NIP_RE.search(scan_text)),
        has_krs=bool(KRS_RE.search(scan_text)),
        social_media=social,
        is_ecommerce=ecommerce,
        has_price=has_price,
        has_cart_action=has_cart_action,
        has_availability=any(
            term in lower for term in ("dostępny", "brak w magazynie", "stan magazynowy")
        ),
        has_variants=bool(document.find_all("select")) and ecommerce,
        has_delivery=any(term in lower for term in ("dostawa", "wysyłka", "odbiór")),
        has_returns=any(term in lower for term in ("zwrot", "odstąpienie od umowy")),
        has_cart=any("koszyk" in (_text(a) + a.attr("href")).casefold() for a in links),
        has_checkout=any(
            "checkout" in a.attr("href").casefold() or "zamówienie" in _text(a).casefold()
            for a in links
        ),
        has_product_images=bool(document.find_all("img")) and ecommerce,
    )
    findings: list[UxFinding] = []
    if not ctas:
        findings.append(
            _finding(
                url,
                "ux.cta.missing",
                UxCategory.CTA,
                "Brak wykrywalnego CTA",
                "W kodzie strony nie znaleziono przycisku ani linku o rozpoznawalnej "
                "funkcji działania.",
                "Dodaj czytelne CTA prowadzące do najważniejszego następnego kroku.",
                severity=Severity.HIGH,
                confidence=Confidence.MEDIUM,
            )
        )
    else:
        unclear = [
            UxOccurrence("cta", c.snippet, line=c.line, note="CTA bez czytelnej nazwy")
            for c in ctas
            if not c.text.strip()
        ]
        if unclear:
            findings.append(
                _finding(
                    url,
                    "ux.cta.name",
                    UxCategory.CTA,
                    "CTA bez czytelnej nazwy",
                    "Nazwa akcji powinna mówić użytkownikowi, co się wydarzy.",
                    "Nadaj elementowi widoczny tekst lub dostępne aria-label.",
                    occurrences=unclear,
                )
            )
        if all(c.location == "footer" for c in ctas):
            findings.append(
                _finding(
                    url,
                    "ux.cta.footer_only",
                    UxCategory.CTA,
                    "CTA występuje tylko w stopce",
                    "Użytkownik musi dotrzeć do końca strony, aby znaleźć wykrywalną akcję.",
                    "Rozważ umieszczenie głównego CTA także w treści lub pierwszym ekranie.",
                    confidence=Confidence.MEDIUM,
                )
            )
        labels = {c.text.casefold().strip() for c in ctas if c.text.strip()}
        repeated = Counter(c.text.casefold().strip() for c in ctas if c.text.strip())
        repeated_count = sum(count for count in repeated.values() if count >= 4)
        if repeated_count:
            findings.append(
                _finding(
                    url,
                    "ux.cta.repeated",
                    UxCategory.CTA,
                    "Silnie powtarzające się CTA",
                    "Te same nazwy CTA powtarzają się co najmniej 4 razy "
                    f"({repeated_count} "
                    f"{plural_pl(repeated_count, 'element', 'elementy', 'elementów')}).",
                    "Sprawdź, czy każde powtórzenie wspiera ścieżkę użytkownika "
                    "i nie tworzy szumu.",
                    severity=Severity.LOW,
                    confidence=Confidence.MEDIUM,
                )
            )
        page_host = urlsplit(url).hostname
        external = [
            c
            for c in ctas
            if c.href.startswith(("http://", "https://"))
            and urlsplit(c.href).hostname not in (None, page_host)
        ]
        if external:
            findings.append(
                _finding(
                    url,
                    "ux.cta.external",
                    UxCategory.CTA,
                    "CTA prowadzi do zewnętrznej domeny",
                    "Wykryto akcję kierującą poza badaną domenę. Może to być zamierzone.",
                    "Zweryfikuj cel, komunikat i ewentualne uprzedzenie użytkownika.",
                    status=RuleStatus.INFO,
                    severity=Severity.LOW,
                    confidence=Confidence.HIGH,
                    occurrences=tuple(
                        UxOccurrence("a", c.snippet, line=c.line, note=c.href) for c in external
                    ),
                )
            )
        if len(labels) >= 5:
            findings.append(
                _finding(
                    url,
                    "ux.cta.competing",
                    UxCategory.CTA,
                    "Wiele konkurujących CTA",
                    "Wykryto co najmniej pięć różnych nazw akcji.",
                    "Ustal jedną akcję główną i ogranicz wizualną konkurencję pozostałych.",
                    confidence=Confidence.LOW,
                    occurrences=tuple(
                        UxOccurrence("cta", c.snippet, line=c.line, note=c.text) for c in ctas[:10]
                    ),
                )
            )
    if not (phone_numbers or emails or forms or has_contact_link or tel_links or mailto_links):
        findings.append(
            _finding(
                url,
                "ux.contact.missing",
                UxCategory.CONTACT,
                "Brak łatwej drogi kontaktu",
                "Nie wykryto telefonu, e-maila, formularza ani linku do kontaktu.",
                "Udostępnij przynajmniej jedną prostą drogę kontaktu.",
                severity=Severity.HIGH,
            )
        )
    if guess.page_type is PageType.HOME and not conversion.contact_on_home:
        findings.append(
            _finding(
                url,
                "ux.contact.home_missing",
                UxCategory.CONTACT,
                "Brak danych kontaktowych na stronie głównej",
                "Na stronie głównej nie wykryto bezpośredniego kontaktu ani formularza.",
                "Rozważ pokazanie telefonu, e-maila, formularza lub wyraźnego linku kontaktowego.",
                severity=Severity.MEDIUM,
                confidence=Confidence.MEDIUM,
            )
        )
    if document.has_tag("footer") and not conversion.contact_in_footer:
        findings.append(
            _finding(
                url,
                "ux.contact.footer_missing",
                UxCategory.CONTACT,
                "Brak kontaktu w stopce",
                "Stopka istnieje, ale nie wykryto w niej telefonu, e-maila ani linku kontaktowego.",
                "Rozważ umieszczenie stałej drogi kontaktu w stopce.",
                status=RuleStatus.INFO,
                severity=Severity.LOW,
                confidence=Confidence.MEDIUM,
            )
        )
    if phone_numbers and not tel_links:
        findings.append(
            _finding(
                url,
                "ux.contact.phone_not_linked",
                UxCategory.CONTACT,
                "Telefon bez linku tel:",
                "Numer telefonu jest widoczny, ale nie jest klikalny.",
                "Opakuj numer linkiem tel:, szczególnie dla użytkowników mobilnych.",
            )
        )
    if emails and not mailto_links:
        findings.append(
            _finding(
                url,
                "ux.contact.email_not_linked",
                UxCategory.CONTACT,
                "E-mail bez linku mailto:",
                "Adres e-mail jest widoczny, ale nie otwiera programu pocztowego.",
                "Dodaj poprawny link mailto:.",
            )
        )
    for index, form in enumerate(forms):
        occ = (UxOccurrence("form", form.snippet, form.selector, note=f"Formularz {index + 1}"),)
        if form.fields >= 10:
            findings.append(
                _finding(
                    url,
                    "ux.form.long",
                    UxCategory.FORMS,
                    "Bardzo długi formularz",
                    f"Formularz ma {form.fields} {plural_pl(form.fields, 'pole', 'pola', 'pól')}.",
                    "Usuń zbędne pola albo podziel formularz na logiczne etapy.",
                    confidence=Confidence.MEDIUM,
                    occurrences=occ,
                )
            )
        if form.required >= 7:
            findings.append(
                _finding(
                    url,
                    "ux.form.required_many",
                    UxCategory.FORMS,
                    "Dużo wymaganych pól",
                    f"Formularz wymaga wypełnienia {form.required} pól.",
                    "Wymagaj tylko danych niezbędnych na tym etapie.",
                    confidence=Confidence.MEDIUM,
                    occurrences=occ,
                )
            )
        if not form.submit:
            findings.append(
                _finding(
                    url,
                    "ux.form.submit_missing",
                    UxCategory.FORMS,
                    "Brak wyraźnego przycisku wysłania",
                    "Formularz nie zawiera button ani input typu submit.",
                    "Dodaj jednoznaczny przycisk wysłania formularza.",
                    severity=Severity.HIGH,
                    occurrences=occ,
                )
            )
        if form.labels_missing:
            findings.append(
                _finding(
                    url,
                    "ux.form.labels_missing",
                    UxCategory.FORMS,
                    "Pola bez etykiet",
                    f"Pola bez powiązanej etykiety: {form.labels_missing}.",
                    "Dodaj label powiązane przez for/id; placeholder nie zastępuje etykiety.",
                    occurrences=occ,
                )
            )
        if form.wrong_email_types or form.wrong_phone_types:
            findings.append(
                _finding(
                    url,
                    "ux.form.input_types",
                    UxCategory.FORMS,
                    "Niedopasowane typy pól kontaktowych",
                    f"E-mail bez type=email: {form.wrong_email_types}; telefon bez type=tel: "
                    f"{form.wrong_phone_types}.",
                    "Ustaw semantyczne typy input, aby ułatwić wprowadzanie danych.",
                    occurrences=occ,
                )
            )
        if form.autocomplete_missing:
            findings.append(
                _finding(
                    url,
                    "ux.form.autocomplete",
                    UxCategory.FORMS,
                    "Brak autocomplete dla typowych danych",
                    f"Pola, dla których warto wskazać autocomplete: {form.autocomplete_missing}.",
                    "Dodaj właściwe tokeny autocomplete dla danych kontaktowych i adresowych.",
                    severity=Severity.LOW,
                    occurrences=occ,
                )
            )
        if form.consent_checkboxes >= 4:
            findings.append(
                _finding(
                    url,
                    "ux.form.consents_many",
                    UxCategory.FORMS,
                    "Wiele pól zgód",
                    f"Wykryto {form.consent_checkboxes} "
                    + plural_pl(
                        form.consent_checkboxes,
                        "pole wyglądające",
                        "pola wyglądające",
                        "pól wyglądających",
                    )
                    + " jak zgody.",
                    "Sprawdź ręcznie, czy wszystkie zgody są potrzebne i jasno opisane; "
                    "nie jest to ocena prawna.",
                    severity=Severity.LOW,
                    confidence=Confidence.LOW,
                    occurrences=occ,
                )
            )
        if form.long_text_fields:
            findings.append(
                _finding(
                    url,
                    "ux.form.long_text",
                    UxCategory.FORMS,
                    "Bardzo długi tekst w formularzu",
                    "W formularzu wykryto blok tekstu dłuższy niż 500 znaków.",
                    "Skróć treść pomocniczą lub przenieś szczegóły poza główny "
                    "przebieg formularza.",
                    severity=Severity.LOW,
                    confidence=Confidence.MEDIUM,
                    occurrences=occ,
                )
            )
        if form.required and not form.required_info:
            findings.append(
                _finding(
                    url,
                    "ux.form.required_info",
                    UxCategory.FORMS,
                    "Brak informacji o polach wymaganych",
                    "Formularz ma wymagane pola, ale nie wykryto objaśnienia oznaczenia.",
                    "Dodaj krótką informację, które pola są wymagane.",
                    severity=Severity.LOW,
                    confidence=Confidence.MEDIUM,
                    occurrences=occ,
                )
            )
    if not navs:
        findings.append(
            _finding(
                url,
                "ux.nav.missing",
                UxCategory.NAVIGATION,
                "Brak głównej nawigacji",
                "Nie znaleziono semantycznego elementu nav.",
                "Dodaj czytelną główną nawigację; jeśli menu ma inną strukturę, "
                "oznacz je semantycznie.",
                confidence=Confidence.MEDIUM,
            )
        )
    if len(nav_links) > 12:
        findings.append(
            _finding(
                url,
                "ux.nav.too_many",
                UxCategory.NAVIGATION,
                "Bardzo dużo pozycji nawigacji",
                f"W elementach nav wykryto {len(nav_links)} "
                f"{plural_pl(len(nav_links), 'link', 'linki', 'linków')}.",
                "Pogrupuj pozycje i ogranicz główny poziom menu.",
                confidence=Confidence.MEDIUM,
            )
        )
    if duplicate_nav:
        findings.append(
            _finding(
                url,
                "ux.nav.duplicates",
                UxCategory.NAVIGATION,
                "Powtarzające się pozycje menu",
                f"Powtórzenia nazw w nawigacji: {duplicate_nav}.",
                "Usuń niepotrzebne duplikaty lub rozróżnij nazwy celów.",
                severity=Severity.LOW,
            )
        )
    if navs and not has_contact_link:
        findings.append(
            _finding(
                url,
                "ux.nav.no_contact",
                UxCategory.NAVIGATION,
                "Brak kontaktu w nawigacji",
                "W linkach strony nie wykryto pozycji kontaktowej.",
                "Dodaj łatwo dostępną drogę do kontaktu.",
                confidence=Confidence.MEDIUM,
            )
        )
    if navs and not has_offer_link and guess.page_type is not PageType.PRODUCT:
        findings.append(
            _finding(
                url,
                "ux.nav.no_offer",
                UxCategory.NAVIGATION,
                "Brak oferty lub usług w menu",
                "W nawigacji nie wykryto linku do oferty, usług ani produktów.",
                "Ułatw przejście do głównej oferty firmy.",
                severity=Severity.LOW,
                confidence=Confidence.MEDIUM,
            )
        )
    if not ux.h1_count:
        findings.append(
            _finding(
                url,
                "ux.hero.h1_missing",
                UxCategory.HERO,
                "Brak H1 opisującego stronę",
                "Nie wykryto głównego nagłówka H1.",
                "Dodaj jeden zrozumiały nagłówek opisujący temat lub ofertę strony.",
            )
        )
    if ux.long_paragraphs:
        findings.append(
            _finding(
                url,
                "ux.readability.long_paragraphs",
                UxCategory.STRUCTURE,
                "Bardzo długie bloki tekstu",
                f"Akapity dłuższe niż 500 znaków: {ux.long_paragraphs}.",
                "Podziel tekst śródtytułami, listami i krótszymi akapitami.",
                severity=Severity.LOW,
                confidence=Confidence.MEDIUM,
            )
        )
    if not trust:
        findings.append(
            _finding(
                url,
                "ux.trust.not_detected",
                UxCategory.TRUST,
                "Nie wykryto typowych sygnałów zaufania",
                "Nie znaleziono rozpoznawalnych w tekście opinii, realizacji, certyfikatów, "
                "partnerów ani zespołu.",
                "Rozważ pokazanie adekwatnych dowodów wiarygodności; brak nie jest "
                "automatycznie błędem.",
                status=RuleStatus.INFO,
                severity=Severity.LOW,
                confidence=Confidence.LOW,
            )
        )
    if ecommerce:
        ecommerce_checks = (
            ("price", has_price, "ceny"),
            ("cart_action", has_cart_action, "akcji dodania do koszyka"),
            ("availability", conversion.has_availability, "informacji o dostępności"),
            ("delivery", conversion.has_delivery, "informacji o dostawie"),
            ("returns", conversion.has_returns, "informacji o zwrotach"),
            ("images", conversion.has_product_images, "zdjęć produktu"),
        )
        for key, present, label in ecommerce_checks:
            if not present:
                findings.append(
                    _finding(
                        url,
                        f"ux.ecommerce.{key}",
                        UxCategory.ECOMMERCE,
                        f"Brak {label} na stronie produktu/sklepu",
                        f"Heurystyka rozpoznała kontekst e-commerce, ale nie wykryła {label}.",
                        f"Sprawdź, czy {label} powinny być widoczne na tym typie strony.",
                        severity=Severity.MEDIUM
                        if key in {"price", "cart_action"}
                        else Severity.LOW,
                        confidence=Confidence.MEDIUM,
                    )
                )
    if is_local:
        for key, present, label in (
            ("phone", bool(phone_numbers or tel_links), "telefonu"),
            ("address", conversion.has_address, "adresu"),
            ("hours", conversion.has_hours, "godzin otwarcia"),
            ("map", conversion.has_map, "mapy"),
            ("form", bool(forms), "formularza kontaktowego"),
            ("area", conversion.has_service_area, "obszaru działania"),
        ):
            if not present:
                findings.append(
                    _finding(
                        url,
                        f"ux.local.{key}",
                        UxCategory.LOCAL,
                        f"Nie wykryto {label}",
                        "Strona wygląda jak lokalna firma usługowa; ten element może ułatwić "
                        "kontakt, ale nie jest obowiązkowy.",
                        f"Rozważ dodanie {label}, jeżeli jest istotny dla klientów.",
                        status=RuleStatus.INFO,
                        severity=Severity.LOW,
                        confidence=Confidence.LOW,
                    )
                )
    manual = (
        _manual(
            url,
            UxCategory.CTA,
            "cta_copy",
            "Czy CTA jest przekonujące?",
            "Automat wykrywa element i nazwę, ale nie potrafi ocenić siły komunikatu.",
        ),
        _manual(
            url,
            UxCategory.STRUCTURE,
            "logical_layout",
            "Czy układ jest logiczny?",
            "Kolejność treści trzeba ocenić względem intencji użytkownika.",
        ),
        _manual(
            url,
            UxCategory.STRUCTURE,
            "copy",
            "Czy copy jest zrozumiałe?",
            "Język, ton i jasność obietnicy wymagają oceny człowieka.",
        ),
        _manual(
            url,
            UxCategory.CTA,
            "offer",
            "Czy oferta jest jasna?",
            "Sama obecność nagłówków i CTA nie potwierdza zrozumiałości oferty.",
        ),
        _manual(
            url,
            UxCategory.TRUST,
            "trust_quality",
            "Czy strona buduje zaufanie?",
            "Automat nie potwierdza prawdziwości opinii, certyfikatów ani realizacji.",
        ),
        _manual(
            url,
            UxCategory.HERO,
            "hierarchy",
            "Czy hierarchia wizualna jest dobra?",
            "Wymaga oceny kompletnego wyglądu strony.",
        ),
        _manual(
            url,
            UxCategory.TRUST,
            "photos",
            "Czy zdjęcia wyglądają profesjonalnie?",
            "Etap 10 nie używa analizy obrazu ani AI.",
        ),
        _manual(
            url,
            UxCategory.ECOMMERCE,
            "purchase_flow",
            "Czy proces zakupowy jest intuicyjny?",
            "Nie wykonujemy transakcji ani wysyłania danych.",
        ),
        _manual(
            url,
            UxCategory.FORMS,
            "form_effort",
            "Czy formularz nie jest psychologicznie zbyt wymagający?",
            "Liczby pól są mierzalne, ale odczuwany wysiłek zależy od kontekstu.",
        ),
        _manual(
            url,
            UxCategory.HERO,
            "first_impression",
            "Czy pierwsze wrażenie jest dobre?",
            "To ocena jakościowa, której nie należy przedstawiać jako automatycznego błędu.",
        ),
    )
    return PageUxAudit(url, ux, conversion, tuple(findings), manual)
