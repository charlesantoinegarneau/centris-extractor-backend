# -*- coding: utf-8 -*-
"""
Module d'extraction de données depuis les PDF Centris
Utilise la logique d'extraction éprouvée du script extract_centris_expected_flat.py
"""

import re
import io
import pdfplumber
from typing import List, Dict, Any, Tuple, Optional


# ------------------ Regex patterns from working extractor ------------------

# Footer courant : "No Centris 12345678 - Page 1 de N ..."
RE_CENTRIS_FOOTER = re.compile(r"No\s+Centris\s+(\d{5,8})\s*-\s*Page", re.I)
# Variante en corps/entête : "No Centris : 12345678" ou "No Centris 12345678"
RE_CENTRIS_ANY = re.compile(r"No\s*Centris\s*[: ]\s*(\d{5,8})", re.I)

RE_GENRE = re.compile(r"Genre de propriété\s+([^\n]+)", re.I)
# Patterns pour extraction des prix - format amélioré
RE_PRIX_ACTUEL = re.compile(r"(?:Dernier prix|Prix actuel)\s+([^\n]+)", re.I)
RE_PRIX_ORIGINAL = re.compile(r"Prix original\s+([^\n]+)", re.I)
# Pattern pour prix combiné dans certains PDFs
RE_PRIX_COMBINE = re.compile(r"(\d[\d\s,]*\s*\$)\s*/\s*(\d[\d\s,]*\s*\$)", re.I)

# Code postal canadien : L D L [ ]? D L D (exclut D,F,I,O,Q,U)
RE_POSTAL_CA = re.compile(
    r"\b[ABCEGHJ-NPRSTVXY]\d[ABCEGHJ-NPRSTVXY]\s?\d[ABCEGHJ-NPRSTVXY]\d\b", re.I
)

# "Sommaire financier" est suivi d'une ligne d'adresse complète fiable
RE_SOMMAIRE = re.compile(r"Sommaire financier\s+([^\n]+)", re.I)

# Délimiteurs de blocs
RE_OWNER_BLOCK_START = re.compile(r"Propri[ée]taire(?:\(s\))?\s+Repr[ée]sentant(?:\(s\))?", re.I)
RE_BROKER_BLOCK_START = re.compile(r"Courtier\(s\)\s+inscripteur\(s\)", re.I)
RE_BLOCK_END = re.compile(
    r"(?:D[ée]claration du courtier|Sommaire financier|No\s+Centris\s+\d{5,8}\s*(?:-|:)\s*Page|La pr[ée]sente ne constitue)",
    re.I,
)

# Téléphone / Emails (section courtiers)
RE_PHONE = re.compile(r"(?:\+?1[\s\.-]?)?(?:\(?\d{3}\)?[\s\.-]?\d{3}[\s\.-]?\d{4})")
RE_EMAIL = re.compile(r"[A-Z0-9._%+\-]+@[A-Z0-9.\-]+\.[A-Z]{2,}", re.I)


# ------------------ Utils from working extractor ------------------

def normalize_space(s: str) -> str:
    return re.sub(r"[ \t\u00A0]+", " ", s.strip())

def unique_preserve(seq: List[str]) -> List[str]:
    seen = set()
    out = []
    for x in seq:
        key = x.strip().lower()
        if key and key not in seen:
            seen.add(key)
            out.append(x.strip())
    return out

def looks_like_name(s: str) -> bool:
    s = s.strip()
    if not s or any(x in s.lower() for x in ["agence immobilière", "société par actions"]):
        return False
    if "http" in s.lower() or "www." in s.lower():
        return False
    if re.fullmatch(r"[\d\-\s,]+", s):  # téléphone seul
        return False
    if re.search(r"@|\.(ca|com|net|org)\b", s, flags=re.I):  # email seul
        return False
    if re.fullmatch(r"[A-Z0-9 .,'-/&]+", s) and not re.search(r"[a-zéèàâêîôûïüç]", s):
        return False
    return True


# ------------------ PDF reading functions ------------------

def read_pdf_text_by_page(file_content: bytes) -> List[str]:
    """Read PDF content and return text by page"""
    pages_text: List[str] = []
    with pdfplumber.open(io.BytesIO(file_content)) as pdf:
        for page in pdf.pages:
            # Tolérances serrées -> texte plus propre/stable
            txt = page.extract_text(x_tolerance=2, y_tolerance=2) or ""
            pages_text.append(txt)
    return pages_text


def group_pages_by_centris(pages_text: List[str]) -> Dict[str, str]:
    """Group pages by Centris number"""
    buckets: Dict[str, List[str]] = {}
    current: Optional[str] = None

    for txt in pages_text:
        m = RE_CENTRIS_FOOTER.search(txt)
        cid = m.group(1) if m else None
        if not cid:
            m2 = RE_CENTRIS_ANY.search(txt)
            if m2:
                cid = m2.group(1)

        if cid:
            current = cid
            buckets.setdefault(current, []).append(txt)
        else:
            if current:
                buckets.setdefault(current, []).append(txt)

    return {k: "\n".join(v) for k, v in buckets.items()}


# ------------------ Field parsing functions ------------------

def parse_adresse_complete_and_quartier(full_text: str) -> Tuple[str, str]:
    """Parse complete address and neighborhood"""
    m = RE_SOMMAIRE.search(full_text)
    adresse_complete = ""
    quartier = ""
    if m:
        line = normalize_space(m.group(1))
        adresse_complete = line
        q = re.search(r"\(([^)]+)\)", line)
        if q:
            quartier = normalize_space(q.group(1))
        else:
            q2 = re.search(r"Montr[ée]al\s*\(([^)]+)\)", full_text, flags=re.I)
            if q2:
                quartier = normalize_space(q2.group(1))
    else:
        # Fallback : heuristique "ligne d'adresse en tête de fiche"
        lines = [normalize_space(x) for x in full_text.splitlines() if x.strip()]
        for i, line in enumerate(lines[:40]):
            if re.match(r"^\d{1,6}\s+\S+", line):
                tail = " ".join(lines[i: i + 4])
                m2 = RE_POSTAL_CA.search(tail)
                if m2:
                    pos = tail.find(m2.group(0))
                    adresse_complete = normalize_space(tail[: pos + len(m2.group(0))])
                else:
                    adresse_complete = line
                q3 = re.search(r"\(([^)]+)\)", tail)
                if q3:
                    quartier = normalize_space(q3.group(1))
                break
    return adresse_complete, quartier


def parse_genre(full_text: str) -> str:
    """Parse property type"""
    m = RE_GENRE.search(full_text)
    return normalize_space(m.group(1)) if m else ""


def parse_prix(full_text: str) -> Tuple[str, str]:
    """Extract current and original prices"""
    # Chercher d'abord le prix actuel
    m_actuel = RE_PRIX_ACTUEL.search(full_text)
    m_orig = RE_PRIX_ORIGINAL.search(full_text)
    
    prix_actuel = normalize_space(m_actuel.group(1)) if m_actuel else ""
    prix_original = normalize_space(m_orig.group(1)) if m_orig else ""
    
    # Essayer de trouver un format combiné dans le texte
    m_combine = RE_PRIX_COMBINE.search(full_text)
    if m_combine:
        prix_actuel = normalize_space(m_combine.group(1))
        prix_original = normalize_space(m_combine.group(2))
    
    return prix_actuel, prix_original


def slice_block(full_text: str, start_re: re.Pattern, end_re: re.Pattern = RE_BLOCK_END) -> str:
    """Extract text block between regex patterns"""
    m_start = start_re.search(full_text)
    if not m_start:
        return ""
    start = m_start.end()
    m_end = end_re.search(full_text, start)
    end = m_end.start() if m_end else len(full_text)
    return full_text[start:end]


def parse_owner_rep(full_text: str) -> Tuple[str, str]:
    """Parse owners and representatives with addresses"""
    block = slice_block(full_text, RE_OWNER_BLOCK_START)
    if not block:
        return "", ""

    lines = [normalize_space(x) for x in block.splitlines() if x.strip()]
    lines = [l for l in lines if not re.fullmatch(r"Propri[ée]taire(?:\(s\))?\s+Repr[ée]sentant(?:\(s\))?", l, flags=re.I)]

    owners, reps = [], []
    used_spans = set()

    for i, line in enumerate(lines):
        if i in used_spans:
            continue
        if not RE_POSTAL_CA.search(line):
            continue

        addr_lines = [line]
        used = {i}

        j = i - 1
        while j >= 0 and j not in used and (lines[j][:1].isdigit() or "," in lines[j] or "QC" in lines[j].upper()):
            addr_lines.insert(0, lines[j])
            used.add(j)
            j -= 1

        name = ""
        name_idx = j
        if 0 <= name_idx < len(lines) and looks_like_name(lines[name_idx]):
            name = lines[name_idx].strip()
            used.add(name_idx)

        name_clean = re.sub(r"\((?:F|A)\)", "", name, flags=re.I)
        name_clean = re.sub(r"\(Mandataire\)", "(Mandataire)", name_clean, flags=re.I)
        name_clean = normalize_space(name_clean)
        adresse = normalize_space(", ".join(addr_lines))

        target = reps if "(Mandataire" in name_clean else owners
        if name_clean and adresse:
            item = f"{name_clean} — {adresse}"
        elif adresse:
            item = adresse
        else:
            continue

        if item.strip():
            target.append(item)

        used_spans |= used

    owners = unique_preserve(owners)
    reps = unique_preserve(reps)
    return "; ".join(owners), "; ".join(reps)


def parse_brokers(full_text: str) -> Tuple[str, str, str]:
    """Extract broker names, phones, and emails"""
    block = slice_block(full_text, RE_BROKER_BLOCK_START)
    if not block:
        return "", "", ""

    lines = [normalize_space(x) for x in block.splitlines() if x.strip()]

    phones = unique_preserve(RE_PHONE.findall(block))
    emails = unique_preserve(RE_EMAIL.findall(block))

    cand_names = []
    for l in lines[:4]:
        if looks_like_name(l):
            parts = l.split()
            group = []
            for w in parts:
                if re.search(r"[a-zéèàâêîôûïüç]", w) and not re.search(r"(inc\.?|agence|immobili[èe]re|immobilier)", w, flags=re.I):
                    group.append(w)
            if group:
                cand_names.append(" ".join(group[:3]))

    # Inférence depuis emails prenom.nom@
    for em in emails:
        local = em.split("@", 1)[0]
        if "." in local or "-" in local or "_" in local:
            maybe = " ".join(p.capitalize() for p in re.split(r"[._\-]+", local) if p)
            if len(maybe.split()) >= 2 and len(maybe) <= 40:
                cand_names.append(maybe)

    names = unique_preserve(cand_names)

    return "; ".join(names), "; ".join(phones), "; ".join(emails)


# ------------------ Main extraction functions ------------------

def extract_properties_from_pdf(file_content: bytes, filename: str) -> List[Dict[str, Any]]:
    """
    Extract property data from Centris PDF using proven extraction logic
    
    Args:
        file_content: Binary PDF content
        filename: PDF filename
    
    Returns:
        List of extracted properties with complete data structure
    """
    try:
        # Read PDF and group by Centris number
        pages = read_pdf_text_by_page(file_content)
        grouped = group_pages_by_centris(pages)
        
        properties = []
        
        for centris_num, text in sorted(grouped.items()):
            # Extract all fields using proven patterns
            adresse_complete, quartier = parse_adresse_complete_and_quartier(text)
            genre = parse_genre(text)
            prix_actuel, prix_original = parse_prix(text)
            owners, reps = parse_owner_rep(text)
            broker_names, broker_phones, broker_emails = parse_brokers(text)
            
            # Build property data structure matching expected format
            property_data = {
                'Centris #': centris_num,
                'Adresse complète': adresse_complete,
                'Quartier': quartier,
                'Type de propriété': genre,
                'Prix actuel': prix_actuel,
                'Prix original': prix_original,
                'Propriétaire(s): nom(s) et adresse(s)': owners,
                'Représentant(s): nom(s) et adresse(s)': reps if reps.strip() else "—",
                'Courtier(s): nom(s)': broker_names,
                'Courtier(s): téléphone(s)': broker_phones,
                'Courtier(s): courriel(s)': broker_emails,
                
                # Also provide basic fields for backward compatibility
                'address': adresse_complete,
                'price': prix_actuel,
                'type': genre,
                'city': quartier.split('/')[0] if '/' in quartier else quartier,
                'street': adresse_complete.split(',')[0] if ',' in adresse_complete else adresse_complete
            }
            
            properties.append(property_data)
        
        return properties
        
    except Exception as e:
        print(f"Erreur lors de l'extraction PDF: {e}")
        # Return empty list on error - frontend will fall back to demo data
        return []


# ------------------ Legacy compatibility functions ------------------

def extract_pdf_data(pdf_path: str) -> List[Dict[str, Any]]:
    """Legacy wrapper for file path input"""
    try:
        with open(pdf_path, 'rb') as f:
            file_content = f.read()
        return extract_properties_from_pdf(file_content, pdf_path)
    except Exception as e:
        print(f"Erreur lecture fichier PDF: {e}")
        return []


def extract_centris_detailed(pdf_path: str) -> Dict[str, Any]:
    """
    More detailed extraction with metadata
    """
    result = {
        "success": False,
        "filename": pdf_path.split('/')[-1],
        "total_properties": 0,
        "properties": [],
        "extraction_method": "centris_proven_extraction",
        "errors": []
    }
    
    try:
        properties = extract_pdf_data(pdf_path)
        result["properties"] = properties
        result["total_properties"] = len(properties)
        result["success"] = True
        
    except Exception as e:
        result["errors"].append(str(e))
        result["success"] = False
    
    return result


# For backward compatibility with the FastAPI main.py
def extract_pdf_data_wrapper(pdf_path: str) -> List[Dict[str, Any]]:
    """Wrapper function for main.py compatibility"""
    return extract_pdf_data(pdf_path)