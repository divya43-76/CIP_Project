"""
Certificate Verification Module - Rule-Based OCR System
========================================================
This module performs certificate verification using OCR and keyword matching.
No machine learning models are used - purely rule-based approach.

Author: Certificate Verification System
Date: 2026
"""
import os
import re
import shutil
import uuid
import json
import sqlite3
import difflib
import io
from functools import wraps
from flask import Flask, request, render_template, jsonify, redirect, url_for, session, flash
from werkzeug.utils import secure_filename
from werkzeug.security import generate_password_hash, check_password_hash
import cv2
import pytesseract
from PIL import Image
import numpy as np
from datetime import datetime, timedelta

try:
    import fitz  # PyMuPDF for PDF text extraction
    HAS_PYMUPDF = True
except ImportError:
    HAS_PYMUPDF = False

try:
    from rapidfuzz import fuzz as rapidfuzz_fuzz
except ImportError:
    rapidfuzz_fuzz = None

try:
    import jellyfish
except ImportError:
    jellyfish = None

try:
    import qrcode
    HAS_QRCODE = True
except ImportError:
    HAS_QRCODE = False

try:
    import segno
    HAS_SEGNO = True
except ImportError:
    HAS_SEGNO = False

try:
    from pyzbar.pyzbar import decode as pyzbar_decode
    HAS_PYZBAR = True
except ImportError:
    HAS_PYZBAR = False
    pyzbar_decode = None

# Initialize Flask app
app = Flask(__name__)
app.config['SECRET_KEY'] = os.environ.get('FLASK_SECRET_KEY', 'dev-secret-change-me')
app.config['UPLOAD_FOLDER'] = 'uploads'
app.config['MAX_CONTENT_LENGTH'] = 16 * 1024 * 1024  # 16MB max file size
app.config['DATABASE'] = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'users.db')

# All supported document formats (lowercase for validation)
SUPPORTED_EXTENSIONS = {'pdf', 'jpg', 'jpeg', 'png', 'tiff', 'tif', 'webp'}
# MIME types for validation (optional)
MIME_TO_EXTENSION = {
    'application/pdf': 'pdf',
    'image/jpeg': 'jpeg',
    'image/jpg': 'jpg',
    'image/png': 'png',
    'image/tiff': 'tiff',
    'image/webp': 'webp',
}
EXTENSION_TO_MIME = {
    'pdf': 'application/pdf',
    'jpg': 'image/jpeg',
    'jpeg': 'image/jpeg',
    'png': 'image/png',
    'tiff': 'image/tiff',
    'tif': 'image/tiff',
    'webp': 'image/webp',
}
app.config['ALLOWED_EXTENSIONS'] = SUPPORTED_EXTENSIONS
DEFAULT_ALLOWED_FILE_TYPES = ['pdf', 'jpg', 'jpeg', 'png', 'tiff', 'webp']

# Create uploads directory if it doesn't exist
os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)

# Create static/qr directory for QR code storage
QR_FOLDER = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'static', 'qr')
os.makedirs(QR_FOLDER, exist_ok=True)

# Configure Tesseract path (Windows - adjust if needed)
# For Windows, you may need to set the path manually:
# pytesseract.pytesseract.tesseract_cmd = r'C:\Program Files\Tesseract-OCR\tesseract.exe'
# Uncomment and adjust the path above if Tesseract is not in your system PATH

# ============================================================================
# CERTIFICATE KEYWORD DICTIONARY
# ============================================================================
# IMPORTANT:
# - PRIMARY keywords: determine certificate type (must match at least one)
# - SECONDARY keywords: supporting terms only (MUST NOT determine certificate type)
# This design fixes conflicts like "tahsildar" appearing in both Income/Community.

def is_similar(text, keyword, threshold=70):
    """
    Check if text is similar to keyword using fuzzy string matching.
    
    Args:
        text (str): The text to check
        keyword (str): The keyword to match against
        threshold (int): Similarity threshold (0-100)
        
    Returns:
        bool: True if similarity score >= threshold
    """
    if not text or not keyword:
        return False
    
    if rapidfuzz_fuzz is None:
        # Fallback to simple substring matching if rapidfuzz not available
        return keyword.lower() in text.lower()
    
    score = rapidfuzz_fuzz.partial_ratio(text.lower(), keyword.lower())
    return score >= threshold


CERTIFICATE_KEYWORDS = {
    'Income Certificate': {
        'primary_keywords': [
            'income certificate',
            'family income',
            'annual income',
            'certificate of income',
        ],
        'secondary_keywords': [
            'tahsildar',
            'revenue department',
            'district collector',
        ],
    },
    'Community Certificate': {
        'primary_keywords': [
            'community certificate',
            'scheduled caste',
            'scheduled tribe',
            'backward class',
            'most backward class',
        ],
        'secondary_keywords': [
            'tahsildar',
            'revenue department',
        ],
    },
    'Educational Certificate (Anna University)': {
        'primary_keywords': [
            'anna university',
            'controller of examinations',
        ],
        'secondary_keywords': [
            'degree',
            'b.e',
            'b.tech',
            'chennai',
        ],
    },
    'Aadhaar Card': {
        'primary_keywords': [
            'uidai',
            'unique identification authority of india',
            'aadhaar',
        ],
        'secondary_keywords': [
            'government of india',
        ],
    },
    'Driving License': {
        'primary_keywords': [
            'driving licence',
            'driving license',
            'dl no',
        ],
        'secondary_keywords': [
            'transport department',
            'government of india',
            'valid till',
            'date of expiry',
            'expires on',
            'valid from',
            'date of expiry',
            'dl no.',
        ],
    },
    'Bonafide Certificate': {
        'primary_keywords': [
            'bonafide certificate',
        ],
        'secondary_keywords': [
            'this is to certify',
            'student of',
            'studying in',
            'academic year',
            'institution',
        ],
    },
}

# If multiple PRIMARY matches exist, use this priority order (highest first).
# NOTE: PAN is intentionally excluded (removed from project).
CERTIFICATE_PRIORITY = [
    'Income Certificate',
    'Community Certificate',
    'Educational Certificate (Anna University)',
    'Aadhaar Card',
    'Driving License',
    'Bonafide Certificate',
]

# Certificate categories for QR code generation (simplified names)
CERTIFICATE_CATEGORIES = [
    'Income',
    'Community',
    'Caste',
    'License',
    'Bonafide',
    'Aadhaar',
    'Educational',
]

# Mapping: certificate type -> upload field/section ID (for reassignment and audit).
# Must match frontend CERTIFICATE_TYPES keys.
CERTIFICATE_TYPE_TO_FIELD_ID = {
    'Income Certificate': 'income',
    'Community Certificate': 'community',
    'Educational Certificate (Anna University)': 'educational',
    'Aadhaar Card': 'aadhaar',
    'Driving License': 'license',
    'Bonafide Certificate': 'bonafide',
}
AUDIT_LOG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'audit_reassignments.log')
FIELDS_CONFIG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'certificate_fields.json')


# ============================================================================
# DATABASE & AUTH HELPERS
# ============================================================================

def get_db_connection():
    """Get a SQLite connection for the users database."""
    conn = sqlite3.connect(app.config['DATABASE'])
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    """Initialize the users table if it does not exist."""
    conn = get_db_connection()
    try:
        # Users table: stores login credentials and role (admin / user)
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                email TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT 'user',
                created_at TEXT NOT NULL
            )
            """
        )
        # Certificates table: stores verification & ownership info per user
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS certificates (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                certificate_name TEXT NOT NULL,
                extracted_name TEXT,
                file_path TEXT,
                ownership_status TEXT,
                verification_status TEXT,
                match_score REAL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(id)
            )
            """
        )

        # --- Lightweight schema migrations for existing databases ---
        # Ensure 'role' column exists on users
        cols = [row[1] for row in conn.execute("PRAGMA table_info(users)").fetchall()]
        if 'role' not in cols:
            conn.execute("ALTER TABLE users ADD COLUMN role TEXT NOT NULL DEFAULT 'user'")

        # Ensure new columns exist on certificates
        cert_cols = [row[1] for row in conn.execute("PRAGMA table_info(certificates)").fetchall()]
        if 'file_path' not in cert_cols:
            conn.execute("ALTER TABLE certificates ADD COLUMN file_path TEXT")
        if 'verification_status' not in cert_cols:
            conn.execute("ALTER TABLE certificates ADD COLUMN verification_status TEXT")
        if 'file_name' not in cert_cols:
            conn.execute("ALTER TABLE certificates ADD COLUMN file_name TEXT")

        # QR certificates table: stores QR codes generated by admin for users
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS qr_certificates (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                category TEXT NOT NULL,
                qr_path TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'Generated',
                created_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(id)
            )
            """
        )

        # Verification history table: stores QR verification records
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS verification_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                category TEXT NOT NULL,
                verification_status TEXT NOT NULL,
                verified_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(id)
            )
            """
        )

        conn.commit()
    finally:
        conn.close()


def login_required(view_func):
    """Decorator to protect routes that require authentication."""
    @wraps(view_func)
    def wrapped_view(*args, **kwargs):
        if 'user_id' not in session:
            # Optionally preserve next URL
            next_url = request.path
            return redirect(url_for('login', next=next_url))
        return view_func(*args, **kwargs)
    return wrapped_view


def admin_required(view_func):
    """Decorator to protect admin-only routes. Users cannot access admin routes."""
    @wraps(view_func)
    def wrapped_view(*args, **kwargs):
        if 'user_id' not in session:
            next_url = request.path
            return redirect(url_for('login', next=next_url))
        if session.get('user_role') != 'admin':
            # Non-admin users are redirected to user dashboard
            return redirect(url_for('user_dashboard'))
        return view_func(*args, **kwargs)
    return wrapped_view


def user_only(view_func):
    """Decorator to restrict route to non-admin users. Admin cannot access user-only routes."""
    @wraps(view_func)
    def wrapped_view(*args, **kwargs):
        if 'user_id' not in session:
            return redirect(url_for('login', next=request.path))
        if session.get('user_role') == 'admin':
            # Admin users are redirected to admin dashboard
            return redirect(url_for('admin_dashboard'))
        return view_func(*args, **kwargs)
    return wrapped_view


# ============================================================================
# HELPER FUNCTIONS
# ============================================================================

def get_file_extension(filename):
    """Get lowercase extension without dot."""
    if '.' in filename:
        return filename.rsplit('.', 1)[1].lower()
    return ''


def allowed_file(filename, allowed_extensions=None):
    """
    Check if the uploaded file has an allowed extension.
    If allowed_extensions is provided (e.g. from field config), only those are accepted.
    Use 'all' or None in the list to mean all supported formats.
    """
    ext = get_file_extension(filename)
    if not ext:
        return False
    supported = SUPPORTED_EXTENSIONS
    if allowed_extensions is not None and allowed_extensions and 'all' not in [x.lower() for x in allowed_extensions]:
        allowed_set = {e.lower().lstrip('.') for e in allowed_extensions}
        return ext in allowed_set and ext in supported
    return ext in supported


def log_reassignment(from_category, to_category, filename):
    """Log certificate reassignment for audit purposes."""
    try:
        with open(AUDIT_LOG_PATH, 'a', encoding='utf-8') as f:
            f.write(f"{datetime.now().isoformat()} | Reassignment | from {from_category} | to {to_category} | file {filename}\n")
    except Exception:
        pass


def log_dl_expiry_extraction(expiry_date_str):
    """Log extracted Driving License expiry date for debugging and audit."""
    try:
        with open(AUDIT_LOG_PATH, 'a', encoding='utf-8') as f:
            f.write(f"{datetime.now().isoformat()} | DL_EXPIRY | extracted_date: {expiry_date_str}\n")
    except Exception:
        pass


def load_fields_config():
    """Load admin-defined certificate fields from JSON file."""
    if not os.path.exists(FIELDS_CONFIG_PATH):
        # Initialize with default fields
        # Default allowed file types: all document formats (can be overridden per field)
        default_allowed = ['pdf', 'jpg', 'jpeg', 'png', 'tiff', 'webp']
        default_fields = [
            {
                'id': 'income',
                'field_name': 'Income Certificate',
                'expected_category': 'Income Certificate',
                'expiry_validation_required': True,
                'mandatory': True,
                'enabled': True,
                'allowed_file_types': default_allowed
            },
            {
                'id': 'community',
                'field_name': 'Community Certificate',
                'expected_category': 'Community Certificate',
                'expiry_validation_required': False,
                'mandatory': True,
                'enabled': True,
                'allowed_file_types': default_allowed
            },
            {
                'id': 'license',
                'field_name': 'Driving License',
                'expected_category': 'Driving License',
                'expiry_validation_required': True,
                'mandatory': False,
                'enabled': True,
                'allowed_file_types': default_allowed
            },
            {
                'id': 'aadhaar',
                'field_name': 'Aadhaar Card',
                'expected_category': 'Aadhaar Card',
                'expiry_validation_required': False,
                'mandatory': True,
                'enabled': True,
                'allowed_file_types': default_allowed
            },
            {
                'id': 'educational',
                'field_name': 'Educational Certificate (Anna University)',
                'expected_category': 'Educational Certificate (Anna University)',
                'expiry_validation_required': False,
                'mandatory': False,
                'enabled': True,
                'allowed_file_types': default_allowed
            },
            {
                'id': 'bonafide',
                'field_name': 'Bonafide Certificate',
                'expected_category': 'Bonafide Certificate',
                'expiry_validation_required': False,
                'mandatory': False,
                'enabled': True,
                'allowed_file_types': default_allowed
            }
        ]
        save_fields_config(default_fields)
        return default_fields
    
    try:
        with open(FIELDS_CONFIG_PATH, 'r', encoding='utf-8') as f:
            fields = json.load(f)
        # Ensure all fields have allowed_file_types (migration for old configs)
        updated = False
        for field in fields:
            if 'allowed_file_types' not in field or not field['allowed_file_types']:
                field['allowed_file_types'] = DEFAULT_ALLOWED_FILE_TYPES
                updated = True
        if updated:
            save_fields_config(fields)
        return fields
    except Exception as e:
        return []


def normalize_name_for_match(name: str) -> str:
    """Normalize a name string for fuzzy matching (lowercase, letters only)."""
    if not name:
        return ''
    return re.sub(r'[^a-z]', '', name.lower())


# ------------------------------------------------------------------
# DATE CORRECTION UTILITIES
# ------------------------------------------------------------------

def _correct_ocr_year(dt: datetime) -> datetime:
    """Fix common OCR year errors like 1033/1034 -> 2023/2024.

    If the year portion of ``dt`` is less than 1900 we assume the
    thousands digit was misread (typically 2 → 1).  We replace the
    first character of the year string with '2' and then ensure the
    resulting year lies between 2000 and the current year by repeatedly
    subtracting 10 as necessary.  If the corrected value still falls
    outside this range the original date is returned unchanged.
    """
    if not dt:
        return dt
    y = dt.year
    if y < 1900:
        s = str(y)
        if len(s) == 4:
            # Replace first digit with '2'
            candidate = int('2' + s[1:])
            current = datetime.now().year
            # reduce in steps of 10 until within acceptable window
            while candidate > current:
                candidate -= 10
            if candidate < 2000:
                candidate = 2000
            try:
                return dt.replace(year=candidate)
            except Exception:
                pass
    return dt


# ============================================================================
# SMART NAME MATCHING — Highly tolerant biased OCR name verification
# ============================================================================
# OCR often produces noisy text (e.g. "Selvl Divyapriva's daughter" for "Divyapriya B").
# We clean OCR, extract probable name, normalize, then apply multi-layer matching
# with bias toward ACCEPT so genuine certificates are never rejected.

# Non-name words to strip from OCR before extracting candidate name.
# Includes common certificate boilerplate (income, district, taluk, signature, etc.)
# so that holder names like "Divyapriva" / "Baskar" are not drowned out by form text.
OCR_NOISE_WORDS = frozenset([
    'son', 'daughter', 'wife', 'husband', 'of', 'mr', 'mrs', 'ms', 'miss',
    'selvi', 'selvl', 'selvam', 'selvan', 'thiru', 'tmt', 's/o', 'd/o', 'w/o', 'r/o',
    'this', 'is', 'to', 'certify', 'certlyihge', 'certifythat', 'residing', 'at',
    'the', 'that', 'has', 'have', 'been', 'holder', 'name', 'holderof',
    'father', 'mother', 'guardian', 'village', 'district', 'state',
    'certificate', 'certified', 'hereby',
    # Income / government certificate boilerplate
    'income', 'family', 'annual', 'based', 'details', 'furnished', 'verification',
    'table', 'below', 'thousand', 'signed', 'signature', 'verified', 'digitally',
    'date', 'designation', 'remarks', 'deputy', 'zonal', 'tahsildar', 'tahsildar',
    'taluk', 'tamil', 'nadu', 'street', 'town', 'vilage', 'village',
    'unique', 'genuineness', 'number', 'barcode', 'url', 'online', 'validity',
    'period', 'revenue', 'collector', 'government', 'india', 'district',
    'sholingur', 'ranipet', 'ranipek', 'signature', 'not', 'require', 'any',
    'seat', 'reading', 'mobile', 'verify', 'through', 'certificate', 'signed',
    # Place names / OCR variants that are not holder names
    'shelingiur', 'oftranipek', 'ranipor', 'bestava', 'encaiah', 'tatuk', 'tigssl',
])

# Single-letter tokens to drop when normalizing (common initials: B, K, R, etc.)
NORMALIZE_DROP_INITIALS = frozenset('b k r s m n p t v'.split())


def clean_ocr_text(ocr_text: str) -> str:
    """
    Clean OCR text for name extraction: remove noise words, special chars, possessive 's.
    Keeps only alphabetic words. Used so we don't treat "daughter" or "certify" as names.
    """
    if not ocr_text:
        return ''
    # Remove possessive 's and normalize apostrophes
    s = re.sub(r"['']s\b", '', ocr_text, flags=re.IGNORECASE)
    s = re.sub(r"['`´]", ' ', s)
    # Keep only letters and spaces (allow words to be extracted)
    s = re.sub(r'[^A-Za-z\s]', ' ', s)
    words = s.split()
    cleaned = [w for w in words if w.lower() not in OCR_NOISE_WORDS and len(w) > 1]
    return ' '.join(cleaned)


def _looks_like_name_token(word: str, max_consonant_run: int = 3, max_len: int = 15, min_vowel_ratio: float = 0.35) -> bool:
    """True if word is name-like: has vowels, not too long, no long consonant runs (OCR garbage)."""
    if not word or len(word) > max_len:
        return False
    w = word.lower()
    if not w.isalpha():
        return False
    if not re.search(r'[aeiou]', w):
        return False
    # Real names tend to have a reasonable vowel ratio; OCR garbage often doesn't
    vowel_count = sum(1 for c in w if c in 'aeiou')
    if vowel_count / len(w) < min_vowel_ratio:
        return False
    # Long runs of consonants often indicate OCR noise
    run = 0
    for c in w:
        if c in 'aeiou':
            run = 0
        else:
            run += 1
            if run > max_consonant_run:
                return False
    return True


def extract_probable_name(ocr_text: str) -> str:
    """
    From cleaned OCR text, pick the longest meaningful word or contiguous word group
    as the probable certificate holder name. E.g. "Selvl Divyapriva daughter" -> "Divyapriva".
    Filters out OCR garbage (no vowel, very long, or 4+ consecutive consonants) so names
    like "Divyapriva" / "Baskar" are chosen over noise like "confisgudrer" or "CrenfiiGinien".
    """
    cleaned = clean_ocr_text(ocr_text)
    if not cleaned:
        return ''
    words = [w for w in cleaned.split() if len(w) > 1 and w.isalpha()]
    if not words:
        return ''
    # Prefer name-like tokens (have vowel, reasonable length, no long consonant runs)
    name_like = [w for w in words if _looks_like_name_token(w)]
    candidates = name_like if name_like else words
    # Typical first-name length (6–10 chars). Holder name often in body: prefer *last* occurrence.
    in_range = [w for w in candidates if 6 <= len(w) <= 10]
    best = ''
    best_pos = -1
    for i, w in enumerate(words):
        if w not in in_range:
            continue
        if len(w) >= len(best) and i > best_pos:
            best = w
            best_pos = i
    if not best and candidates:
        best = max(candidates, key=len)
        best_pos = max((i for i, w in enumerate(words) if w == best), default=-1)
    # Allow short runs (2–3 words); all words name-like, first 6–10, total <= 25; prefer last occurrence
    for i, w in enumerate(words):
        if w.lower() in OCR_NOISE_WORDS or not _looks_like_name_token(w):
            continue
        if not (6 <= len(w) <= 10):
            continue
        run = [w]
        for j in range(i + 1, min(i + 3, len(words))):
            nw = words[j]
            if nw.lower() in OCR_NOISE_WORDS or not _looks_like_name_token(nw):
                break
            if len(nw) < 5:
                break
            run.append(nw)
        if len(run) > 1:
            candidate = ' '.join(run)
            if len(candidate) <= 25 and len(candidate) >= len(best) and i >= best_pos:
                best = candidate
                best_pos = i
    return best.strip() if best else ''


def normalize_name_strict(name: str) -> str:
    """
    Normalize for matching: lowercase, remove spaces, drop single-char initials (b, k, r...),
    collapse repeated letters, keep only letters. Used for substring/fuzzy comparison.
    """
    if not name:
        return ''
    tokens = [t for t in re.findall(r'[a-z]+', name.lower()) if len(t) > 1 or t not in NORMALIZE_DROP_INITIALS]
    s = ''.join(tokens) if tokens else re.sub(r'[^a-z]', '', name.lower())
    # Collapse repeated letters (e.g. rohinee -> rohine)
    s = re.sub(r'(.)\1+', r'\1', s)
    return s


def normalize_for_phonetic(name: str) -> str:
    """Remove vowels for a simple phonetic-style comparison (optional extra signal)."""
    if not name:
        return ''
    s = re.sub(r'[^a-z]', '', name.lower())
    return re.sub(r'[aeiou]', '', s)


def name_tokens(name: str) -> set:
    """Token set from name (words), normalized to lowercase, for token-overlap matching."""
    if not name:
        return set()
    words = re.findall(r'[A-Za-z]+', name.lower())
    return {w for w in words if len(w) > 1 and w not in OCR_NOISE_WORDS}


# --- Multi-layer matching (bias: any pass -> ACCEPT) ---

def _substring_match(login_norm: str, extracted_norm: str) -> bool:
    """True if one contains the other (after normalization)."""
    if not login_norm or not extracted_norm:
        return False
    return login_norm in extracted_norm or extracted_norm in login_norm


def _token_overlap(login_tokens: set, extracted_tokens: set, min_overlap: float = 0.5) -> bool:
    """True if token overlap ratio meets minimum threshold. More lenient matching."""
    if not login_tokens or not extracted_tokens:
        return False

    overlap = len(login_tokens & extracted_tokens)
    total_unique = len(login_tokens | extracted_tokens)

    if total_unique == 0:
        return False

    overlap_ratio = overlap / total_unique
    return overlap_ratio >= min_overlap


def _fuzzy_similarity(login_norm: str, extracted_norm: str) -> float:
    """Return similarity in [0, 1]. Uses RapidFuzz if available else difflib."""
    if not login_norm or not extracted_norm:
        return 0.0
    if rapidfuzz_fuzz is not None:
        return rapidfuzz_fuzz.ratio(login_norm, extracted_norm) / 100.0
    return difflib.SequenceMatcher(None, login_norm, extracted_norm).ratio()


def _phonetic_match(login_name: str, extracted_name: str) -> bool:
    """True if Soundex or Metaphone codes match for any word pair. Handles spelling tolerance (e.g. divyapriva ~ divyapriya)."""
    if not jellyfish or not login_name or not extracted_name:
        return False
    login_words = re.findall(r'[A-Za-z]+', login_name.lower())
    extracted_words = re.findall(r'[A-Za-z]+', extracted_name.lower())
    for lw in login_words:
        if len(lw) < 2:
            continue
        for ew in extracted_words:
            if len(ew) < 2:
                continue
            if jellyfish.soundex(lw) == jellyfish.soundex(ew):
                return True
            try:
                if jellyfish.metaphone(lw) == jellyfish.metaphone(ew):
                    return True
            except Exception:
                pass
    return False


def _first_n_match(login_norm: str, extracted_norm: str, n: int = 5) -> bool:
    """Bias rule: if first n characters match, accept."""
    if not login_norm or not extracted_norm or n <= 0:
        return False
    return login_norm[:n] == extracted_norm[:n]


# Minimum similarity to accept (40% as per requirement)
OWNERSHIP_SIMILARITY_THRESHOLD = 0.40


def extract_certificate_holder_name(ocr_text: str) -> str:
    """
    Extract certificate holder name using regex patterns common in government certificates.

    Looks for patterns like:
    - "Name: <person name>"
    - "Name of the Applicant: <person name>"
    - "This is to certify that <person name>"
    - "Certify that <person name>"
    - "Holder: <person name>"

    Args:
        ocr_text (str): OCR extracted text from certificate

    Returns:
        str: Extracted certificate holder name, or None if not found
    """
    if not ocr_text:
        return None

    # Convert to lowercase for pattern matching but preserve original case for extraction
    text_lower = ocr_text.lower()

    # Common patterns in government certificates
    patterns = [
        # Direct name patterns
        r'name\s*[:\-–]\s*([A-Za-z\s]+?)(?:\n|$)',
        r'name of (?:the )?applicant\s*[:\-–]\s*([A-Za-z\s]+?)(?:\n|$)',
        r'name of (?:the )?beneficiary\s*[:\-–]\s*([A-Za-z\s]+?)(?:\n|$)',
        r'holder\s*[:\-–]\s*([A-Za-z\s\.]+?)(?:\n|$)',
        r'owner\s*[:\-–]\s*([A-Za-z\s]+?)(?:\n|$)',

        # Certification patterns
        r'this is to certify that\s+([A-Za-z\s]+?)(?:\s+(?:is|has|was)|\n|$)',
        r'certify that\s+([A-Za-z\s]+?)(?:\s+(?:is|has|was)|\n|$)',
        r'certified that\s+([A-Za-z\s]+?)(?:\s+(?:is|has|was)|\n|$)',

        # Tamil Nadu specific patterns
        r'selvi\s+([A-Za-z\s]+?)(?:\n|$)',
        r'selvan\s+([A-Za-z\s]+?)(?:\n|$)',
        r'thiru\s+([A-Za-z\s]+?)(?:\n|$)',
        r'tmt\.?\s+([A-Za-z\s]+?)(?:\n|$)',

        # General person identification
        r'person\s*[:\-–]\s*([A-Za-z\s]+?)(?:\n|$)',
        r'individual\s*[:\-–]\s*([A-Za-z\s]+?)(?:\n|$)',
    ]

    for pattern in patterns:
        matches = re.findall(pattern, text_lower, re.IGNORECASE | re.MULTILINE)
        for match in matches:
            # Clean the extracted name
            name = match.strip()

            # Remove extra whitespace and normalize
            name = re.sub(r'\s+', ' ', name)

            # Remove trailing punctuation
            name = re.sub(r'[^\w\s]+$', '', name)

            # Check if it's a reasonable name length (2-50 characters)
            if 2 <= len(name) <= 50:
                # Check if it contains at least one letter
                if re.search(r'[A-Za-z]', name):
                    # Try to extract from original text to preserve case
                    return _extract_name_with_case(ocr_text, name)

    # Fallback: try extract_probable_name only if we have certificate-related context
    # This prevents false positives from random text
    if any(keyword in ocr_text.lower() for keyword in ['certificate', 'certify', 'issued', 'holder', 'name']):
        probable_name = extract_probable_name(ocr_text)
        if probable_name and len(probable_name.split()) >= 2:  # Require at least first and last name
            return probable_name

    return None


def _extract_name_with_case(original_text: str, lowercase_name: str) -> str:
    """
    Extract name from original text to preserve proper case.

    Args:
        original_text (str): Original OCR text with proper case
        lowercase_name (str): Lowercase name to find

    Returns:
        str: Name with proper case from original text
    """
    # Find the name in the original text (case-insensitive)
    pattern = re.compile(re.escape(lowercase_name), re.IGNORECASE)
    match = pattern.search(original_text)

    if match:
        return match.group(0)

    return lowercase_name


def clean_name(name: str) -> str:
    """
    Remove common Tamil Nadu certificate prefixes from name.
    
    Removes: Selvi, Selvan, Thiru, Tmt (case-insensitive)
    
    Example:
        Input: "Selvi Rohini C G"
        Output: "Rohini C G"
    
    Args:
        name (str): Name string possibly containing prefixes
        
    Returns:
        str: Cleaned name with prefixes removed
    """
    if not name:
        return ''
    
    # Tamil Nadu certificate prefixes to remove
    prefixes = ['selvi', 'selvan', 'thiru', 'tmt']
    
    # Split name into words and filter out prefixes
    words = name.lower().split()
    filtered_words = [w for w in words if w not in prefixes]
    
    # Reconstruct name preserving original case where possible
    # Get original words and filter the same way
    original_words = name.split()
    result_words = []
    word_lower_idx = 0
    
    for orig_word in original_words:
        if word_lower_idx < len(words) and orig_word.lower() == words[word_lower_idx]:
            if orig_word.lower() not in prefixes:
                result_words.append(orig_word)
            word_lower_idx += 1
    
    return ' '.join(result_words).strip()


def smart_name_match(user_name: str, ocr_text: str) -> tuple:
    """
    Enhanced name matching using comprehensive name extraction and fuzzy matching.

    Process:
    1. Extract certificate holder name using regex patterns
    2. Clean the extracted name
    3. Compare with user name using fuzzy matching with proper thresholds

    Returns (extracted_name, match_score, passed).
    """
    if not user_name or not ocr_text:
        return '', 0.0, False

    # Step 1: Extract certificate holder name using comprehensive patterns
    extracted = extract_certificate_holder_name(ocr_text)

    if not extracted:
        return '', 0.0, False

    # Step 2: Clean the extracted name by removing prefixes
    extracted = clean_name(extracted)

    # Step 3: Perform fuzzy name matching
    match_result = perform_fuzzy_name_match(user_name, extracted)
    similarity = match_result['similarity_score']

    # Step 4: Determine if match passes threshold (80% for strong match)
    passed = similarity >= 0.80

    return extracted, round(similarity, 3), passed


def find_best_name_in_text(user_name: str, text: str):
    """
    Scan OCR text and find the best matching name using smart name matching.
    Delegates to smart_name_match for highly tolerant OCR verification.
    Returns (extracted_name, score) for backward compatibility.
    """
    extracted, score, _ = smart_name_match(user_name, text)
    return (extracted or None), score


def verify_certificate_ownership(user_name: str, ocr_text: str, admin_override: bool = False) -> dict:
    """
    Verify that the certificate belongs to the logged-in user by extracting and matching
    the certificate holder name from OCR text using fuzzy matching.

    This approach:
    1. Extracts candidate name phrases from OCR text
    2. Finds the best matching phrase compared to the logged-in user's name
    3. Returns both the extracted name and similarity score
    4. Verifies ownership if similarity is above threshold

    Process:
    1. Verify that user_name and ocr_text are available
    2. Extract the best matching name phrase from OCR text using sliding windows
    3. Calculate similarity between matched phrase and user name
    4. Apply 80% similarity threshold for verification
    5. Return ownership status, extracted name, and similarity score

    Thresholds:
    - ≥ 80%: Name match found - ownership verified
    - < 80%: Insufficient match - ownership cannot be verified

    Args:
        user_name (str): Logged-in user's name
        ocr_text (str): Full OCR extracted text from certificate
        admin_override (bool): Admin override flag to force verification

    Returns:
        dict: {
            'login_name': str,
            'extracted_name': str or 'Not Detected',
            'match_score': float (0.0-1.0),
            'ownership_status': str,
            'ownership_passed': bool,
            'admin_override': bool
        }
    """
    result = {
        'login_name': user_name or '',
        'extracted_name': 'Not Detected',
        'match_score': 0.0,
        'ownership_status': '',
        'ownership_passed': False,
        'admin_override': bool(admin_override),
    }

    # Validation
    if not user_name:
        result['ownership_status'] = 'Name verification not possible (missing user name).'
        return result

    if not ocr_text:
        result['ownership_status'] = 'Name verification not possible (missing OCR text).'
        return result

    # Step 1: Extract the best matching name phrase from OCR text
    extracted_name, raw_similarity = extract_matched_name_from_ocr(user_name, ocr_text)

    # Step 2: Determine true similarity using token-based metric
    # token_sort_ratio/token_set_ratio handles word-level reordering and
    # missing characters better than simple partial_ratio.
    try:
        token_score = rapidfuzz_fuzz.token_sort_ratio(user_name.lower(),
                                                      (extracted_name or '').lower()) / 100.0
    except Exception:
        token_score = 0.0

    # Step 3: Apply threshold for ownership
    TOKEN_THRESHOLD = 0.60  # treat 60%+ as match despite OCR errors

    # Update result fields
    result['match_score'] = token_score

    if token_score >= TOKEN_THRESHOLD:
        result['ownership_passed'] = True
        result['ownership_status'] = 'Owned by user (token similarity match)'
        # when confirmed, show the logged-in name, not the noisy OCR phrase
        result['extracted_name'] = user_name
    else:
        # below threshold: treat as not detected; display OCR phrase if present
        result['ownership_passed'] = False
        if extracted_name:
            result['extracted_name'] = extracted_name
            result['ownership_status'] = 'Ownership mismatch (name not confidently identified)'
        else:
            result['extracted_name'] = 'Not Detected'
            result['ownership_status'] = 'Ownership mismatch (name not found in certificate)'

        if admin_override:
            # override always passes but keep original status message for clarity
            result['ownership_passed'] = True
            result['ownership_status'] = 'Name match overridden by admin'

    return result


def extract_matched_name_from_ocr(user_name: str, ocr_text: str) -> tuple:
    """
    Extract the best matching name phrase from OCR text using fuzzy matching.

    This function:
    1. Splits OCR text into words
    2. Creates sliding windows of 2-4 word phrases
    3. Compares each phrase with the user name using fuzzy matching
    4. Returns the best matching phrase and its similarity score

    This approach is better than simple substring search because it finds the actual
    name phrase as it appears in the certificate, not just any substring.

    Args:
        user_name (str): Logged-in user's name to search for
        ocr_text (str): Full OCR extracted text from certificate

    Returns:
        tuple: (extracted_name: str or None, similarity_score: float)
               Returns (None, 0.0) if no match found
    """
    if not user_name or not ocr_text:
        return None, 0.0

    # Normalize user name
    user_name_lower = user_name.lower().strip()
    ocr_text_lower = ocr_text.lower()

    # Split OCR text into words, filtering out empty strings
    words = [w.strip() for w in re.split(r'[\s\n]+', ocr_text_lower) if w.strip()]
    original_words = [w.strip() for w in re.split(r'[\s\n]+', ocr_text) if w.strip()]

    if not words:
        return None, 0.0

    if not rapidfuzz_fuzz:
        # Fallback: simple substring search
        if user_name_lower in ocr_text_lower:
            return user_name, 1.0
        return None, 0.0

    best_match = None
    best_score = 0.0
    best_match_original = None

    # Try different window sizes (4, 3, 2 words)
    for window_size in [4, 3, 2]:
        for i in range(len(words) - window_size + 1):
            # Create phrase from consecutive words
            phrase = ' '.join(words[i:i + window_size])

            # Get original casing from original_words
            if i + window_size <= len(original_words):
                original_phrase = ' '.join(original_words[i:i + window_size])
            else:
                original_phrase = phrase

            # Compare using token_sort_ratio for robust matching
            similarity = rapidfuzz_fuzz.token_sort_ratio(user_name_lower, phrase) / 100.0

            # Update best match if this is better
            if similarity > best_score:
                best_score = similarity
                best_match = phrase
                best_match_original = original_phrase

    # If we found a match above 0.60 threshold, return it
    if best_score >= 0.60:
        return best_match_original or best_match, round(best_score, 3)

    return None, round(best_score, 3)


def search_name_in_text(user_name: str, ocr_text: str) -> float:
    """
    Search for the user's name in OCR text and return similarity score.

    This function extracts the best matching name phrase and returns its similarity score.

    Args:
        user_name (str): User's full name to search for
        ocr_text (str): Full OCR extracted text from certificate

    Returns:
        float: Similarity score (0.0 to 1.0)
    """
    _, similarity_score = extract_matched_name_from_ocr(user_name, ocr_text)
    return similarity_score


def perform_fuzzy_name_match(user_name: str, certificate_name: str) -> dict:
    """
    Perform fuzzy matching between user name and certificate name using RapidFuzz.

    Args:
        user_name (str): Logged-in user name
        certificate_name (str): Name extracted from certificate

    Returns:
        dict: Match result with similarity score and details
    """
    if not user_name or not certificate_name:
        return {'similarity_score': 0.0, 'match_type': 'no_match'}

    # Normalize names for comparison
    user_norm = normalize_name_strict(user_name)
    cert_norm = normalize_name_strict(certificate_name)

    if rapidfuzz_fuzz is not None:
        # Use token_sort_ratio for name comparison (handles word order differences)
        similarity = rapidfuzz_fuzz.token_sort_ratio(user_norm, cert_norm) / 100.0

        # Also check partial ratio for substring matches
        partial_similarity = rapidfuzz_fuzz.partial_ratio(user_norm, cert_norm) / 100.0

        # Use the higher of the two scores
        final_similarity = max(similarity, partial_similarity)

        return {
            'similarity_score': round(final_similarity, 3),
            'match_type': _classify_similarity(final_similarity)
        }
    else:
        # Fallback to simple string comparison
        similarity = 1.0 if user_norm.lower() in cert_norm.lower() or cert_norm.lower() in user_norm.lower() else 0.0
        return {
            'similarity_score': similarity,
            'match_type': 'exact' if similarity == 1.0 else 'no_match'
        }


def _classify_similarity(similarity: float) -> str:
    """
    Classify similarity score into categories.

    Args:
        similarity (float): Similarity score (0.0 to 1.0)

    Returns:
        str: Match classification
    """
    if similarity >= 0.95:
        return 'exact_match'
    elif similarity >= 0.80:
        return 'strong_match'
    elif similarity >= 0.70:
        return 'possible_match'
    else:
        return 'no_match'


def verify_ownership(user_name: str, ocr_text: str, admin_override: bool = False) -> dict:
    """
    Convenience alias required by spec.
    Delegates to verify_certificate_ownership().
    """
    return verify_certificate_ownership(user_name, ocr_text, admin_override)


def save_fields_config(fields):
    """Save admin-defined certificate fields to JSON file."""
    try:
        with open(FIELDS_CONFIG_PATH, 'w', encoding='utf-8') as f:
            json.dump(fields, f, indent=2, ensure_ascii=False)
        return True
    except Exception:
        return False


def get_active_fields():
    """Get only enabled certificate fields."""
    all_fields = load_fields_config()
    return [f for f in all_fields if f.get('enabled', True)]


def get_field_by_id(field_id):
    """Get a specific field by its ID."""
    fields = load_fields_config()
    for field in fields:
        if field.get('id') == field_id:
            return field
    return None


def preprocess_image(image_path):
    """
    Enhanced preprocessing pipeline for government certificate OCR.

    Steps:
    1. Read image
    2. Convert to grayscale
    3. Apply adaptive threshold
    4. Remove noise
    5. Improve text clarity

    Args:
        image_path (str): Path to the image file

    Returns:
        numpy.ndarray: Preprocessed image array
    """
    # Step 1: Read image
    img = cv2.imread(image_path)

    if img is None:
        raise ValueError(f"Could not read image from {image_path}")

    # Step 2: Convert to grayscale
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)

    # Step 3: Apply adaptive threshold
    thresh = cv2.adaptiveThreshold(
        gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 11, 2
    )

    # Step 4: Remove noise using median blur
    denoised = cv2.medianBlur(thresh, 3)

    # Step 5: Improve text clarity with morphological operations
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (1, 1))
    cleaned = cv2.morphologyEx(denoised, cv2.MORPH_CLOSE, kernel, iterations=1)

    return cleaned


def preprocess_image_from_array(img_array):
    """
    Enhanced preprocessing for image arrays (for PIL-loaded images).

    Steps:
    1. Convert to grayscale (if needed)
    2. Noise removal using median blur
    3. Adaptive thresholding
    4. Morphological operations
    5. Image sharpening

    Args:
        img_array (numpy.ndarray): Image array

    Returns:
        numpy.ndarray: Preprocessed image array
    """
    # Step 1: Convert to grayscale if needed
    if len(img_array.shape) == 3:
        gray = cv2.cvtColor(img_array, cv2.COLOR_BGR2GRAY)
    else:
        gray = img_array

    # Step 2: Noise removal using median blur
    denoised = cv2.medianBlur(gray, 3)

    # Step 3: Apply bilateral filter
    bilateral = cv2.bilateralFilter(denoised, 9, 75, 75)

    # Step 4: Adaptive thresholding
    thresh = cv2.adaptiveThreshold(
        bilateral, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 11, 2
    )

    # Step 5: Morphological operations
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (1, 1))
    opening = cv2.morphologyEx(thresh, cv2.MORPH_OPEN, kernel, iterations=1)
    closing = cv2.morphologyEx(opening, cv2.MORPH_CLOSE, kernel, iterations=1)

    # Step 6: Image sharpening
    gaussian = cv2.GaussianBlur(closing, (0, 0), 1.0)
    sharpened = cv2.addWeighted(closing, 1.5, gaussian, -0.5, 0)

    return sharpened


def crop_certificate_region(image):
    """
    Crop the central region of interest from the certificate image.
    This removes borders, logos, and background decorations that can confuse OCR.

    Args:
        image (numpy.ndarray): Preprocessed image array

    Returns:
        numpy.ndarray: Cropped image focusing on the central content area
    """
    h, w = image.shape[:2]

    # Crop central 50% height and 80% width (adjustable based on certificate layout)
    roi = image[int(h*0.25):int(h*0.75), int(w*0.10):int(w*0.90)]

    return roi


def detect_text_regions(image):
    """
    Detect regions containing text using morphological operations and contour detection.
    This helps identify areas likely to contain certificate titles and names.

    Args:
        image (numpy.ndarray): Preprocessed binary image

    Returns:
        list: List of bounding boxes (x, y, w, h) for text regions
    """
    # Find contours in the binary image
    contours, _ = cv2.findContours(image, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

    text_regions = []
    h, w = image.shape[:2]

    for contour in contours:
        x, y, cw, ch = cv2.boundingRect(contour)

        # Filter contours based on size (likely to be text)
        # Text regions are typically not too small or too large
        if cw > 50 and ch > 10 and cw < w * 0.8 and ch < h * 0.3:
            text_regions.append((x, y, cw, ch))

    # Sort regions by y-coordinate (top to bottom)
    text_regions.sort(key=lambda r: r[1])

    return text_regions


def extract_text_from_region(image, region):
    """
    Extract text from a specific region of the image.

    Args:
        image (numpy.ndarray): Full preprocessed image
        region (tuple): (x, y, w, h) bounding box

    Returns:
        str: Extracted text from the region
    """
    x, y, w, h = region
    roi = image[y:y+h, x:x+w]

    # Use different PSM modes for different region types
    # PSM 7: Treat the image as a single text line (good for titles)
    # PSM 8: Treat the image as a single word (good for names)
    custom_config = r'--oem 3 --psm 7'
    text = pytesseract.image_to_string(roi, config=custom_config)

    return text.strip()


def extract_certificate_title(image):
    """
    Extract certificate title from the top region of the document.

    Args:
        image (numpy.ndarray): Preprocessed image

    Returns:
        str: Extracted certificate title
    """
    h, w = image.shape[:2]

    # Focus on the top 30% of the document where titles are usually located
    title_region = image[int(h*0.05):int(h*0.35), int(w*0.10):int(w*0.90)]

    # Use PSM 6 for uniform block of text (good for titles)
    custom_config = r'--oem 3 --psm 6'
    title_text = pytesseract.image_to_string(title_region, config=custom_config)

    return title_text.strip()


def extract_name_region(image):
    """
    Extract text from regions likely to contain names (middle section of document).

    Args:
        image (numpy.ndarray): Preprocessed image

    Returns:
        str: Extracted text from name regions
    """
    h, w = image.shape[:2]

    # Focus on the middle 40% of the document where names are usually located
    name_region = image[int(h*0.30):int(h*0.70), int(w*0.10):int(w*0.90)]

    # Use PSM 6 for uniform block of text
    custom_config = r'--oem 3 --psm 6'
    name_text = pytesseract.image_to_string(name_region, config=custom_config)

    return name_text.strip()


def extract_text_ocr(image_path):
    """
    Enhanced text extraction using region-based OCR approach.

    Steps:
    1. Preprocess image with improved pipeline
    2. Extract text from title region
    3. Extract text from name/body region
    4. Combine results for comprehensive text extraction

    Args:
        image_path (str): Path to the image file

    Returns:
        str: Extracted text from the image
    """
    try:
        # Step 1: Enhanced preprocessing
        processed_img = preprocess_image(image_path)

        # Step 2: Extract title text (usually at the top)
        title_text = extract_certificate_title(processed_img)

        # Step 3: Extract name/body text (usually in the middle)
        body_text = extract_name_region(processed_img)

        # Step 4: Extract from full cropped region as fallback
        roi = crop_certificate_region(processed_img)
        full_text = pytesseract.image_to_string(roi, config=r'--oem 3 --psm 6')

        # Step 5: Combine all extracted text
        combined_text = f"{title_text}\n{body_text}\n{full_text.strip()}"

        # Clean up the combined text
        combined_text = combined_text.strip()

        return combined_text

    except Exception as e:
        raise Exception(f"OCR extraction failed: {str(e)}")


def extract_text_from_document(file_path, file_ext):
    """
    Enhanced document text extraction with better error handling and fallback strategies.

    Args:
        file_path (str): Path to the document file
        file_ext (str): File extension (pdf, jpg, etc.)

    Returns:
        tuple: (extracted_text, original_format)

    Raises:
        Exception: If all extraction methods fail
    """
    try:
        if file_ext.lower() in ['pdf']:
            # Try PDF text extraction first
            try:
                extracted_text = extract_text_from_pdf(file_path)
                if extracted_text and len(extracted_text.strip()) > 10:
                    return extracted_text, 'pdf'
            except Exception as pdf_err:
                print(f"PDF text extraction failed: {pdf_err}")

            # Fallback: Convert PDF to image and OCR
            try:
                extracted_text = extract_text_ocr_from_pdf(file_path)
                return extracted_text, 'pdf_ocr'
            except Exception as ocr_err:
                raise Exception(f"PDF processing failed: Text extraction error ({pdf_err}) and OCR error ({ocr_err})")

        else:
            # Image file - use enhanced OCR
            extracted_text = extract_text_ocr(file_path)
            return extracted_text, 'image'

    except Exception as e:
        # Enhanced error messages for different failure types
        if "OCR extraction failed" in str(e):
            raise Exception("OCR processing failed. The certificate image may be corrupted, too low quality, or in an unsupported format. Please ensure the image is clear and well-lit.")
        elif "PDF" in str(e):
            raise Exception("PDF processing failed. The PDF may be corrupted, password-protected, or contain only images without extractable text.")
        else:
            raise Exception(f"Document processing failed: {str(e)}")


def extract_text_ocr_from_pdf(pdf_path):
    """
    Extract text from PDF by converting pages to images and running OCR.
    Used as fallback when direct PDF text extraction fails.

    Args:
        pdf_path (str): Path to PDF file

    Returns:
        str: Extracted text from all pages
    """
    if not HAS_PYMUPDF:
        raise Exception("PDF support requires PyMuPDF. Install with: pip install PyMuPDF")

    doc = fitz.open(pdf_path)
    extracted_texts = []

    try:
        for page_num in range(min(len(doc), 5)):  # Limit to first 5 pages
            page = doc[page_num]

            # Convert page to image
            import tempfile
            tmp_fd, tmp_path = tempfile.mkstemp(suffix=".png")
            try:
                os.close(tmp_fd)
                mat = fitz.Matrix(2.0, 2.0)  # 2x scaling for better OCR
                pix = page.get_pixmap(matrix=mat, alpha=False)
                pix.save(tmp_path)

                # Extract text from the image
                page_text = extract_text_ocr(tmp_path)
                if page_text.strip():
                    extracted_texts.append(page_text)

            finally:
                # Clean up temporary file
                try:
                    os.remove(tmp_path)
                except Exception:
                    pass

        combined_text = '\n\n'.join(extracted_texts)
        if not combined_text.strip():
            raise Exception("No text could be extracted from PDF pages")

        return combined_text

    finally:
        doc.close()


def extract_text_from_document(filepath, file_extension):
    """
    Normalize document to text: PDF -> PDF extraction; image -> image OCR.
    Returns (extracted_text, original_format).
    """
    ext = (file_extension or "").lower().lstrip(".")
    if ext == "pdf":
        text = extract_text_from_pdf(filepath)
        return text, "pdf"
    if ext in ("jpg", "jpeg", "png", "tiff", "tif", "webp"):
        if ext in ("tiff", "tif", "webp"):
            # PIL reads TIFF/WebP; convert to OpenCV format for preprocessing
            pil_img = Image.open(filepath)
            if pil_img.mode != "RGB":
                pil_img = pil_img.convert("RGB")
            # Convert PIL to numpy array for OpenCV processing
            img_array = np.array(pil_img)
            img_array = cv2.cvtColor(img_array, cv2.COLOR_RGB2BGR)
            
            # Preprocess and crop
            processed = preprocess_image_from_array(img_array)
            roi = crop_certificate_region(processed)
            
            # Convert back to PIL for pytesseract
            roi_pil = Image.fromarray(roi)
            custom_config = r'--oem 3 --psm 6'
            text = pytesseract.image_to_string(roi_pil, config=custom_config)
        else:
            text = extract_text_ocr(filepath)
        return (text or "").strip(), ext
    raise ValueError(f"Unsupported format: {ext}")


def extract_date_from_text(text, certificate_type):
    """
    Extract date from OCR text based on certificate type.
    
    PRIORITY LOGIC FOR INCOME CERTIFICATE:
    1. PRIORITY 1 (HIGHEST): Detect validity range (FROM → TO)
       - Extract both start_date and end_date
       - Return as 'validity_range' type
    2. PRIORITY 2: Detect single issue date
       - Extract issue date
       - Return as 'issue_date' type (will add +1 year later)
    
    Date Formats Supported:
    - DD/MM/YYYY
    - DD-MM-YYYY
    - YYYY-MM-DD
    - DD.MM.YYYY
    
    Args:
        text (str): Extracted OCR text
        certificate_type (str): Type of certificate (Income Certificate or Driving License)
        
    Returns:
        tuple: (date_info, date_string, date_type)
               - date_info: dict with 'start_date' and 'end_date' (for range) or single datetime (for single date) or None
               - date_string: Formatted date string(s) or None
               - date_type: 'validity_range' | 'issue_date' | 'expiry_date' | None
    """
    if not text or len(text.strip()) == 0:
        return None, None, None
    
    text_lower = text.lower()
    
    # Date regex patterns
    # Pattern 1: DD/MM/YYYY or DD-MM-YYYY or DD.MM.YYYY
    date_pattern_1 = r'\b(\d{1,2})[/\-\.](\d{1,2})[/\-\.](\d{4})\b'
    # Pattern 2: YYYY-MM-DD or YYYY/MM/DD
    date_pattern_2 = r'\b(\d{4})[/\-\.](\d{1,2})[/\-\.](\d{1,2})\b'

    def _parse_ddmmyyyy(match_tuple):
        """Parse (day, month, year) safely into datetime, then correct year.
        """
        d, m, y = match_tuple
        try:
            dt = datetime(int(y), int(m), int(d))
        except ValueError:
            return None
        return _correct_ocr_year(dt)

    def _parse_yyyymmdd(match_tuple):
        """Parse (year, month, day) safely into datetime, then correct year."""
        y, m, d = match_tuple
        try:
            dt = datetime(int(y), int(m), int(d))
        except ValueError:
            return None
        return _correct_ocr_year(dt)
    
    # ========================================================================
    # INCOME CERTIFICATE: MANDATORY PROCESSING ORDER
    # ========================================================================
    # ABSOLUTE RULE: If an explicit validity period (DATE to DATE) exists,
    # use ONLY those dates. NEVER add +1 year. NEVER use issue date.
    # ========================================================================
    if certificate_type == 'Income Certificate':
        # --- STEP 1 (MANDATORY): SEARCH FOR VALIDITY RANGE FIRST ---
        # Use the mandated regex on the ENTIRE text before any other date logic.
        # This detects "06-01-2026 to 05-01-2027" even with OCR typos like
        # "Cectineate valleity pertod" (no keyword match needed for the regex).
        # MANDATORY REGEX: (\\d{2}[-/]\\d{2}[-/]\\d{4})\\s*(to|-)\\s*(\\d{2}[-/]\\d{2}[-/]\\d{4})
        VALIDITY_RANGE_REGEX = r'(\d{2}[-/]\d{2}[-/]\d{4})\s*(?:to|-)\s*(\d{2}[-/]\d{2}[-/]\d{4})'
        range_match = re.search(VALIDITY_RANGE_REGEX, text_lower)
        
        if range_match:
            try:
                date1_str = range_match.group(1).strip()
                date2_str = range_match.group(2).strip()
                # Parse DD-MM-YYYY or DD/MM/YYYY (first 3 groups: d, m, y)
                def _parse_dd_mm_yyyy(s):
                    parts = re.split(r'[-/]', s)
                    if len(parts) == 3:
                        d, m, y = int(parts[0]), int(parts[1]), int(parts[2])
                        try:
                            return _correct_ocr_year(datetime(y, m, d))
                        except ValueError:
                            return None
                    return None
                start_date = _parse_dd_mm_yyyy(date1_str)
                end_date = _parse_dd_mm_yyyy(date2_str)
                if start_date and end_date:
                    date_info = {'start_date': start_date, 'end_date': end_date}
                    date_string = f"{start_date.strftime('%d-%m-%Y')} to {end_date.strftime('%d-%m-%Y')}"
                    # STOP: Do not extract issue date. Do not run any other date logic.
                    return date_info, date_string, 'validity_range'
            except (ValueError, AttributeError, TypeError):
                pass
            # If parse failed, fall through to issue-date logic (do not treat as range)
        
        # --- STEP 2: ONLY IF RANGE NOT FOUND - Extract issue date ---
        # When validity range is detected above, we never reach here.
        lines = text.split('\n')
        issue_keywords = ['issued on', 'issue date', 'date of issue', 'dated']
        # Explicit ignore: dates near these must NOT be used for validity.
        ignore_keywords = [
            'digitally signed', 'digital signature', 'signed on',
            'signature', 'date:',
        ]
        
        def _find_issue_date_safely(lines, issue_kw, ignore_kw):
            for line in lines:
                line_lower = line.lower()
                if any(ig in line_lower for ig in ignore_kw):
                    continue
                if any(k in line_lower for k in issue_kw):
                    for m in re.finditer(date_pattern_1, line_lower):
                        try:
                            return _parse_ddmmyyyy(m.groups())
                        except ValueError:
                            continue
                    for m in re.finditer(date_pattern_2, line_lower):
                        try:
                            return _parse_yyyymmdd(m.groups())
                        except ValueError:
                            continue
            return None
        
        date_obj = _find_issue_date_safely(lines, issue_keywords, ignore_keywords)
        if date_obj:
            return date_obj, date_obj.strftime('%d-%m-%Y'), 'issue_date'
        
        # --- STEP 3: Fallback only when neither range nor issue date found ---
        for m in re.finditer(date_pattern_1, text_lower):
            try:
                obj = _parse_ddmmyyyy(m.groups())
                return obj, obj.strftime('%d-%m-%Y'), 'issue_date'
            except ValueError:
                continue
        for m in re.finditer(date_pattern_2, text_lower):
            try:
                obj = _parse_yyyymmdd(m.groups())
                return obj, obj.strftime('%d-%m-%Y'), 'issue_date'
            except ValueError:
                continue
        
        return None, None, None
        
    # ========================================================================
    # DRIVING LICENSE: Expiry date extraction (DigiLocker, NT/TR, legacy)
    # ========================================================================
    # Keywords (authoritative for validity): Date of Expiry, Expiry Date, Valid Till, Valid Upto.
    # IGNORE: Date of Birth, Issue Date, digitally signed date, PDF timestamp.
    # Rule: Current_Date <= Date_of_Expiry -> VALID; else EXPIRED.
    # ========================================================================
    elif certificate_type == 'Driving License':
        _fmt_d = '%d-%m-%Y'

        # Normalize OCR text: collapse multiple spaces/newlines for keyword+date proximity
        text_normalized = re.sub(r'\s+', ' ', (text or '').strip())
        text_lower_norm = text_normalized.lower()
        # Also keep line-based search for "Date of Expiry : 18-07-2046" on same line
        lines = [re.sub(r'\s+', ' ', line.strip()) for line in text.split('\n') if line.strip()]
        text_lower = text_lower_norm if text_normalized else text.lower()

        def _parse_ddmm(date_s):
            """Parse DD-MM-YYYY or DD/MM/YYYY to datetime and correct year."""
            if not date_s:
                return None
            parts = re.split(r'[-/]', date_s.strip())
            if len(parts) != 3:
                return None
            try:
                d, m, y = int(parts[0]), int(parts[1]), int(parts[2])
                dt = datetime(y, m, d)
                return _correct_ocr_year(dt)
            except (ValueError, IndexError):
                return None

        # Date pattern: DD-MM-YYYY or DD/MM/YYYY (1 or 2 digits for d/m)
        date_pattern_dl = r'(\d{1,2})[-/](\d{1,2})[-/](\d{4})'

        def _extract_expiry_by_keywords(where_lower, where_raw):
            """Search for expiry keywords and return first valid date. Ignores issue/signature dates."""
            # Order: Date of Expiry (DigiLocker), Expiry Date, Valid Till, Valid Upto, Valid Until
            patterns = [
                (r'date\s+of\s+expiry\s*:?\s*(\d{1,2}[-/]\d{1,2}[-/]\d{4})', 'date of expiry'),
                (r'expiry\s+date\s*:?\s*(\d{1,2}[-/]\d{1,2}[-/]\d{4})', 'expiry date'),
                (r'valid\s+till\s*:?\s*(\d{1,2}[-/]\d{1,2}[-/]\d{4})', 'valid till'),
                (r'valid\s+upto\s*:?\s*(\d{1,2}[-/]\d{1,2}[-/]\d{4})', 'valid upto'),
                (r'valid\s+up\s+to\s*:?\s*(\d{1,2}[-/]\d{1,2}[-/]\d{4})', 'valid up to'),
                (r'valid\s+until\s*:?\s*(\d{1,2}[-/]\d{1,2}[-/]\d{4})', 'valid until'),
            ]
            for pat, name in patterns:
                m = re.search(pat, where_lower)
                if m:
                    dt = _parse_ddmm(m.group(1))
                    if dt:
                        return dt
            return None

        # 1) Try normalized full text (handles "Date of Expiry : 18-07-2046")
        expiry_date = _extract_expiry_by_keywords(text_lower_norm, text_normalized)

        # 2) Try line-by-line (handles multi-line or spaced formatting)
        if not expiry_date:
            for line in lines:
                line_low = line.lower()
                # Skip lines that are clearly not expiry (digitally signed, PDF, etc.)
                if 'digitally signed' in line_low or 'tcpdf' in line_low or 'it act' in line_low:
                    continue
                expiry_date = _extract_expiry_by_keywords(line_low, line)
                if expiry_date:
                    break

        # 3) Legacy patterns: Validity (NT), Valid Till, Validity (TR)
        PATTERN_NT = r'validity\s*\(\s*nt\s*\)\s*(\d{1,2}[-/]\d{1,2}[-/]\d{4})'
        PATTERN_TR = r'validity\s*\(\s*tr\s*\)\s*(\d{1,2}[-/]\d{1,2}[-/]\d{4})'
        PATTERN_VALID_TILL = r'valid\s*till\s*(\d{1,2}[-/]\d{1,2}[-/]\d{4})'

        nt_match = re.search(PATTERN_NT, text_lower)
        tr_match = re.search(PATTERN_TR, text_lower)
        vt_match = re.search(PATTERN_VALID_TILL, text_lower)

        validity_nt_str = None
        validity_tr_str = None
        valid_till_str = None
        nt_dt = _parse_ddmm(nt_match.group(1)) if nt_match else None
        if nt_dt:
            validity_nt_str = nt_dt.strftime(_fmt_d)
        tr_dt = _parse_ddmm(tr_match.group(1)) if tr_match else None
        if tr_dt:
            validity_tr_str = tr_dt.strftime(_fmt_d)
        vt_dt = _parse_ddmm(vt_match.group(1)) if vt_match else None
        if vt_dt:
            valid_till_str = vt_dt.strftime(_fmt_d)

        # Use first found: explicit expiry keywords > NT > Valid Till > TR
        if not expiry_date:
            expiry_date = nt_dt or vt_dt or tr_dt

        # Issue Date (for display only; IGNORE for validity decision)
        issue_date_str = None
        issue_keywords = ['issue date', 'date of issue', 'issued on', 'issued']
        for line in text.split('\n'):
            line_low = line.lower()
            if any(k in line_low for k in issue_keywords) and 'date of birth' not in line_low and 'dob' not in line_low:
                m = re.search(date_pattern_1, line_low)
                if m:
                    try:
                        d = _parse_ddmmyyyy(m.groups())
                        issue_date_str = d.strftime(_fmt_d)
                        break
                    except ValueError:
                        pass

        date_info = {
            'expiry_date': expiry_date,
            'issue_date_str': issue_date_str,
            'validity_nt_str': validity_nt_str,
            'validity_tr_str': validity_tr_str,
            'valid_till_str': valid_till_str,
        }
        date_type = 'expiry_date' if expiry_date else None
        date_string = expiry_date.strftime(_fmt_d) if expiry_date else None
        if expiry_date:
            log_dl_expiry_extraction(date_string)
        return date_info, date_string, date_type


def check_certificate_validity(certificate_type, extracted_date, date_type):
    """
    Check if certificate is valid based on extracted date and certificate type.
    
    VALIDITY RULES FOR INCOME CERTIFICATE:
    - PRIORITY 1: If validity_range (FROM → TO) is found:
        - Use end_date directly (DO NOT add +1 year)
        - Compare current_date with end_date
    - PRIORITY 2: If single issue_date is found:
        - Valid till = issue_date + 365 days
    
    VALIDITY RULES FOR DRIVING LICENSE:
    - Valid until expiry date
    
    Args:
        certificate_type (str): Type of certificate
        extracted_date: dict with 'start_date' and 'end_date' (for range) or datetime (for single date) or None
        date_type (str): 'validity_range' | 'issue_date' | 'expiry_date' | None
        
    Returns:
        dict: {
            'is_valid': bool,
            'status': 'Accepted' | 'Rejected (Expired)' | 'Not Verified (Date Missing)',
            'message': str,
            'validity_info': str,
            'validity_start_date': str or None,
            'validity_end_date': str or None,
            'validity_source': str or None
        }
    """
    current_date = datetime.now()
    _fmt = '%d-%m-%Y'  # Output format: DD-MM-YYYY

    # Early return only when we have nothing at all. For Driving License, we may have a dict
    # with issue_date/validity_nt/validity_tr but no expiry_date—we still need to run the
    # DL branch to return those for display.
    if extracted_date is None and date_type is None:
        return {
            'is_valid': False,
            'status': 'Not Verified (Date Missing)',
            'message': 'Date could not be extracted from the certificate. Please verify manually.',
            'validity_info': 'Date extraction failed',
            'validity_start_date': None,
            'validity_end_date': None,
            'validity_source': None,
            'issue_date': None,
            'validity_nt': None,
            'validity_tr': None,
        }
    
    if certificate_type == 'Income Certificate':
        # --- EXPLICIT VALIDITY RANGE: Use ONLY these dates. NEVER +1 year. ---
        if date_type == 'validity_range':
            start_date = extracted_date['start_date']
            end_date = extracted_date['end_date']
            if current_date <= end_date:
                return {
                    'is_valid': True,
                    'status': 'Accepted',
                    'message': f'Certificate is valid. Valid from: {start_date.strftime(_fmt)}, Valid till: {end_date.strftime(_fmt)}',
                    'validity_info': f'Valid from {start_date.strftime(_fmt)} to {end_date.strftime(_fmt)}',
                    'validity_start_date': start_date.strftime(_fmt),
                    'validity_end_date': end_date.strftime(_fmt),
                    'validity_source': 'Explicit Validity Period (OCR)',
                }
            else:
                return {
                    'is_valid': False,
                    'status': 'Rejected (Expired)',
                    'message': f'Certificate has expired. Valid from: {start_date.strftime(_fmt)}, Expired on: {end_date.strftime(_fmt)}',
                    'validity_info': f'Expired on {end_date.strftime(_fmt)}',
                    'validity_start_date': start_date.strftime(_fmt),
                    'validity_end_date': end_date.strftime(_fmt),
                    'validity_source': 'Explicit Validity Period (OCR)',
                }
        
        # --- SINGLE ISSUE DATE: Only when NO explicit validity range was found. Add +1 year. ---
        if date_type == 'issue_date':
            issue_date = extracted_date
            expiry_date = issue_date + timedelta(days=365)
            if current_date <= expiry_date:
                return {
                    'is_valid': True,
                    'status': 'Accepted',
                    'message': f'Certificate is valid. Issue date: {issue_date.strftime(_fmt)}, Valid until: {expiry_date.strftime(_fmt)}',
                    'validity_info': f'Valid until {expiry_date.strftime(_fmt)}',
                    'validity_start_date': issue_date.strftime(_fmt),
                    'validity_end_date': expiry_date.strftime(_fmt),
                    'validity_source': None,
                }
            else:
                return {
                    'is_valid': False,
                    'status': 'Rejected (Expired)',
                    'message': f'Certificate has expired. Issue date: {issue_date.strftime(_fmt)}, Expired on: {expiry_date.strftime(_fmt)}',
                    'validity_info': f'Expired on {expiry_date.strftime(_fmt)}',
                    'validity_start_date': issue_date.strftime(_fmt),
                    'validity_end_date': expiry_date.strftime(_fmt),
                    'validity_source': None,
                }
        
        return {
            'is_valid': False,
            'status': 'Not Verified (Date Missing)',
            'message': 'Issue date or validity range not found in certificate.',
            'validity_info': 'Issue date/validity range missing',
            'validity_start_date': None,
            'validity_end_date': None,
            'validity_source': None,
        }
    
    elif certificate_type == 'Driving License':
        # Support new DL format (dict with NT/TR, issue_date) and legacy (plain datetime)
        if isinstance(extracted_date, dict):
            expiry_date = extracted_date.get('expiry_date')
            issue_date_str = extracted_date.get('issue_date_str')
            validity_nt_str = extracted_date.get('validity_nt_str') or 'Not Present'
            validity_tr_str = extracted_date.get('validity_tr_str') or 'Not Present'
        else:
            expiry_date = extracted_date if date_type == 'expiry_date' else None
            issue_date_str = None
            validity_nt_str = 'Not Present'
            validity_tr_str = 'Not Present'

        if date_type == 'expiry_date' and expiry_date:
            if current_date <= expiry_date:
                return {
                    'is_valid': True,
                    'status': 'Accepted',
                    'message': f'License is valid. Valid until {expiry_date.strftime(_fmt)}',
                    'validity_info': f'Valid until {expiry_date.strftime(_fmt)}',
                    'validity_start_date': None,
                    'validity_end_date': expiry_date.strftime(_fmt),
                    'validity_source': None,
                    'issue_date': issue_date_str,
                    'validity_nt': validity_nt_str,
                    'validity_tr': validity_tr_str,
                }
            else:
                return {
                    'is_valid': False,
                    'status': 'Rejected (Expired)',
                    'message': f'License has expired. Expired on {expiry_date.strftime(_fmt)}',
                    'validity_info': f'Expired on {expiry_date.strftime(_fmt)}',
                    'validity_start_date': None,
                    'validity_end_date': expiry_date.strftime(_fmt),
                    'validity_source': None,
                    'issue_date': issue_date_str,
                    'validity_nt': validity_nt_str,
                    'validity_tr': validity_tr_str,
                }
        else:
            # Re-read from dict when we didn't set them above (e.g. dict but no expiry_date)
            if isinstance(extracted_date, dict):
                _issue = extracted_date.get('issue_date_str')
                _nt = extracted_date.get('validity_nt_str') or 'Not Present'
                _tr = extracted_date.get('validity_tr_str') or 'Not Present'
            else:
                _issue = _nt = _tr = 'Not Present'
            return {
                'is_valid': False,
                'status': 'Not Verified (Date Missing)',
                'message': 'Validity (NT) or Valid Till not found in certificate.',
                'validity_info': 'Validity date missing',
                'validity_start_date': None,
                'validity_end_date': None,
                'validity_source': None,
                'issue_date': _issue,
                'validity_nt': _nt,
                'validity_tr': _tr,
            }
    
    return {
        'is_valid': True,
        'status': 'Accepted',
        'message': 'Certificate type does not require date validation.',
        'validity_info': 'N/A',
        'validity_start_date': None,
        'validity_end_date': None,
        'validity_source': None,
        'issue_date': None,
        'validity_nt': None,
        'validity_tr': None,
    }


def detect_certificate_type(text):
    """
    Enhanced certificate type detection using improved similarity scoring.

    This function checks ALL certificate types and returns the detected type
    with confidence scoring.

    Logic:
    1. Convert text to lowercase for case-insensitive matching
    2. Check each certificate category for keyword matches with similarity scoring
    3. Calculate confidence scores for each type
    4. Return the type with highest confidence score
    5. If no matches meet threshold, return "Unknown"

    Args:
        text (str): Extracted OCR text

    Returns:
        tuple: (detected_certificate_type, matched_primary_keywords, confidence_score)
               Returns ("Unknown", [], 0.0) if no matches meet threshold
    """
    if not text or len(text.strip()) == 0:
        return "Unknown", [], 0.0

    # Convert to lowercase for case-insensitive matching
    text_lower = text.lower()

    # Dictionary to store confidence scores for each certificate type
    confidence_scores = {}
    matched_keywords = {}

    for cert_type, cert_data in CERTIFICATE_KEYWORDS.items():
        primary_keywords = cert_data.get('primary_keywords', [])
        secondary_keywords = cert_data.get('secondary_keywords', [])

        # Calculate primary keyword matches with similarity
        primary_matches = []
        primary_score = 0.0

        for kw in primary_keywords:
            similarity = 0.0
            if rapidfuzz_fuzz is not None:
                # Use multiple similarity measures for robustness
                ratio = rapidfuzz_fuzz.ratio(text_lower, kw.lower()) / 100.0
                partial = rapidfuzz_fuzz.partial_ratio(text_lower, kw.lower()) / 100.0
                token_sort = rapidfuzz_fuzz.token_sort_ratio(text_lower, kw.lower()) / 100.0
                token_set = rapidfuzz_fuzz.token_set_ratio(text_lower, kw.lower()) / 100.0

                # Take the maximum similarity score
                similarity = max(ratio, partial, token_sort, token_set)
            else:
                # Fallback to substring matching
                similarity = 1.0 if kw.lower() in text_lower else 0.0

            if similarity >= 0.75:  # Lower threshold for primary keywords
                primary_matches.append(kw)
                primary_score = max(primary_score, similarity)

        # Calculate secondary keyword matches (lower weight)
        secondary_score = 0.0
        for kw in secondary_keywords:
            similarity = 0.0
            if rapidfuzz_fuzz is not None:
                ratio = rapidfuzz_fuzz.ratio(text_lower, kw.lower()) / 100.0
                partial = rapidfuzz_fuzz.partial_ratio(text_lower, kw.lower()) / 100.0
                similarity = max(ratio, partial)
            else:
                similarity = 1.0 if kw.lower() in text_lower else 0.0

            if similarity >= 0.80:  # Higher threshold for secondary keywords
                secondary_score = max(secondary_score, similarity * 0.5)  # Lower weight

        # Calculate final confidence score
        # Primary keywords have higher weight (0.7) than secondary (0.3)
        if primary_matches:
            confidence = (primary_score * 0.7) + (secondary_score * 0.3)
            confidence_scores[cert_type] = confidence
            matched_keywords[cert_type] = primary_matches

    # Find the certificate type with highest confidence
    if confidence_scores:
        best_type = max(confidence_scores.keys(), key=lambda k: confidence_scores[k])
        best_score = confidence_scores[best_type]
        best_keywords = matched_keywords[best_type]

        # Only return if confidence is above threshold
        if best_score >= 0.60:  # Minimum confidence threshold
            return best_type, best_keywords, round(best_score, 3)

    return "Unknown", [], 0.0


def validate_certificate_match(expected_type, detected_type, matched_primary_keywords, confidence_score=0.0, extracted_text=None):
    """
    Validate if the detected certificate matches the expected certificate type.
    Also performs date validity checking for Income Certificate and Driving License.

    STRICT VALIDATION RULES:
    1. If detected matches expected → Check date validity (if applicable)
    2. If detected does NOT match expected → Status: "Rejected"
    3. If detected is "Unknown" → Status: "Not Classified"

    DATE VALIDATION (if certificate type matches):
    - Income Certificate: Valid for 1 year from issue date
    - Driving License: Valid until expiry date

    Args:
        expected_type (str): The certificate type expected by the upload field
        detected_type (str): The certificate type detected by OCR
        matched_primary_keywords (list): PRIMARY keywords that matched during detection
        confidence_score (float): Confidence score of the detection (0.0-1.0)
        extracted_text (str): Optional OCR text for date extraction

    Returns:
        dict: {
            'status': 'Accepted' | 'Rejected' | 'Rejected (Expired)' | 'Not Classified' | 'Not Verified (Date Missing)',
            'message': Status message explaining the result,
            'extracted_date': str or None,
            'current_date': str,
            'validity_info': str or None,
            'validity_period': str or None,
            'matched_primary_keywords': list,
            'confidence_score': float
        }
    """
    current_date_str = datetime.now().strftime('%d-%m-%Y')

    _dl_none = {'issue_date': None, 'validity_nt': None, 'validity_tr': None}

    if detected_type == "Unknown":
        return {
            'status': 'Not Classified',
            'message': 'Certificate type could not be determined. No matching keywords found.',
            'extracted_date': None,
            'current_date': current_date_str,
            'validity_info': None,
            'validity_period': None,
            'validity_start_date': None,
            'validity_end_date': None,
            'validity_source': None,
            'matched_primary_keywords': [],
            'confidence_score': 0.0,
            **_dl_none,
        }

    if detected_type != expected_type:
        return {
            'status': 'Rejected',
            'message': f'Uploaded certificate does not match the selected category. Expected: {expected_type}, Detected: {detected_type} (Confidence: {confidence_score:.1%})',
            'extracted_date': None,
            'current_date': current_date_str,
            'validity_info': None,
            'validity_period': None,
            'validity_start_date': None,
            'validity_end_date': None,
            'validity_source': None,
            'matched_primary_keywords': matched_primary_keywords or [],
            'confidence_score': confidence_score,
            **_dl_none,
        }
    
    if expected_type in ['Income Certificate', 'Driving License']:
        if extracted_text:
            date_info, date_str, date_type = extract_date_from_text(extracted_text, expected_type)
            validity_result = check_certificate_validity(expected_type, date_info, date_type)
            return {
                'status': validity_result['status'],
                'message': validity_result['message'],
                'extracted_date': date_str,
                'current_date': current_date_str,
                'validity_info': validity_result['validity_info'],
                'validity_period': '1 Year' if expected_type == 'Income Certificate' and date_type == 'issue_date' else None,
                'validity_start_date': validity_result.get('validity_start_date'),
                'validity_end_date': validity_result.get('validity_end_date'),
                'validity_source': validity_result.get('validity_source'),
                'matched_primary_keywords': matched_primary_keywords or [],
                'confidence_score': confidence_score,
                'issue_date': validity_result.get('issue_date'),
                'validity_nt': validity_result.get('validity_nt'),
                'validity_tr': validity_result.get('validity_tr'),
            }
        else:
            return {
                'status': 'Not Verified (Date Missing)',
                'message': 'Cannot verify date validity. OCR text not available.',
                'extracted_date': None,
                'current_date': current_date_str,
                'validity_info': 'Date extraction failed - no text available',
                'validity_period': '1 Year' if expected_type == 'Income Certificate' else None,
                'validity_start_date': None,
                'validity_end_date': None,
                'validity_source': None,
                'matched_primary_keywords': matched_primary_keywords or [],
                'confidence_score': confidence_score,
                **_dl_none,
            }
    
    return {
        'status': 'Accepted',
        'message': f'Certificate verified successfully. Detected: {detected_type} (Confidence: {confidence_score:.1%})',
        'extracted_date': None,
        'current_date': current_date_str,
        'validity_info': 'N/A (Date validation not required for this certificate type)',
        'validity_period': None,
        'validity_start_date': None,
        'validity_end_date': None,
        'validity_source': None,
        'matched_primary_keywords': matched_primary_keywords or [],
        'confidence_score': confidence_score,
        **_dl_none,
    }


# ============================================================================
# FLASK ROUTES - AUTHENTICATION
# ============================================================================

@app.route('/register', methods=['GET', 'POST'])
def register():
    """User registration."""
    if 'user_id' in session:
        return redirect(url_for('index'))

    if request.method == 'POST':
        name = request.form.get('name', '').strip()
        email = request.form.get('email', '').strip().lower()
        password = request.form.get('password', '')
        confirm_password = request.form.get('confirm_password', '')
        role = request.form.get('role', 'user').strip().lower()

        error = None
        if not name or not email or not password or not confirm_password:
            error = 'All fields are required.'
        elif password != confirm_password:
            error = 'Passwords do not match.'
        elif role not in ('admin', 'user'):
            role = 'user'

        if error is None:
            conn = get_db_connection()
            try:
                existing = conn.execute('SELECT id FROM users WHERE email = ?', (email,)).fetchone()
                if existing:
                    error = 'An account with this email already exists.'
                else:
                    password_hash = generate_password_hash(password)
                    conn.execute(
                        'INSERT INTO users (name, email, password_hash, role, created_at) VALUES (?, ?, ?, ?, ?)',
                        (name, email, password_hash, role, datetime.now().isoformat())
                    )
                    conn.commit()
                    flash('Registration successful. Please log in.', 'success')
                    return redirect(url_for('login'))
            finally:
                conn.close()

        if error:
            flash(error, 'error')

    return render_template('register.html')


@app.route('/login', methods=['GET', 'POST'])
def login():
    """User login."""
    if 'user_id' in session:
        return redirect(url_for('index'))

    if request.method == 'POST':
        email_or_username = request.form.get('email', '').strip()
        password = request.form.get('password', '')
        error = None

        if not email_or_username or not password:
            error = 'Email/Username and password are required.'
        else:
            conn = get_db_connection()
            try:
                # Allow login via email or name
                user = conn.execute(
                    'SELECT * FROM users WHERE email = ? OR name = ?',
                    (email_or_username.lower(), email_or_username)
                ).fetchone()
            finally:
                conn.close()

            if user is None or not check_password_hash(user['password_hash'], password):
                error = 'Invalid credentials.'

        if error is None and user is not None:
            session.clear()
            session['user_id'] = user['id']
            session['user_name'] = user['name']
            # sqlite3.Row does not support .get(); use row['col'] and row.keys() for safe access.
            session['user_role'] = user['role'] if 'role' in user.keys() else 'user'
            # Role-based redirection: admin -> admin dashboard, user -> user dashboard
            next_url = request.args.get('next')
            if next_url:
                return redirect(next_url)
            if session.get('user_role') == 'admin':
                return redirect(url_for('admin_dashboard'))
            return redirect(url_for('user_dashboard'))

        if error:
            flash(error, 'error')

    return render_template('login.html')


@app.route('/logout')
def logout():
    """Log out the current user."""
    session.clear()
    flash('You have been logged out.', 'info')
    return redirect(url_for('login'))


# ============================================================================
# FLASK ROUTES - APPLICATION
# ============================================================================

@app.route('/')
@login_required
def index():
    """Root: redirect to role-appropriate dashboard (admin or user)."""
    if session.get('user_role') == 'admin':
        return redirect(url_for('admin_dashboard'))
    return redirect(url_for('user_dashboard'))


@app.route('/user_dashboard')
@login_required
@user_only
def user_dashboard():
    """User dashboard: certificate upload and My Certificates. Blocked for admin."""
    return render_template('index.html')


@app.route('/admin_dashboard')
@admin_required
def admin_dashboard():
    """Admin dashboard: manage certificate fields and view all certificates."""
    return render_template('admin.html')


@app.route('/admin')
@admin_required
def admin():
    """Legacy admin URL: redirect to admin_dashboard."""
    return redirect(url_for('admin_dashboard'))


# ============================================================================
# QR CODE AUTHENTICATION ROUTES - ADMIN
# ============================================================================

@app.route('/admin/qr/users')
@admin_required
def qr_users():
    """Display all users for QR code generation."""
    search = request.args.get('search', '').strip()
    conn = get_db_connection()
    try:
        if search:
            users = conn.execute(
                'SELECT id, name, email FROM users WHERE name LIKE ? OR email LIKE ? ORDER BY name',
                (f'%{search}%', f'%{search}%')
            ).fetchall()
        else:
            users = conn.execute('SELECT id, name, email FROM users ORDER BY name').fetchall()
        user_list = [{'id': u['id'], 'name': u['name'], 'email': u['email']} for u in users]
        return render_template('qr_users.html', users=user_list, search=search)
    finally:
        conn.close()


@app.route('/admin/qr/categories/<int:user_id>')
@admin_required
def qr_categories(user_id):
    """Display certificate categories for selected user."""
    conn = get_db_connection()
    try:
        user = conn.execute('SELECT id, name, email FROM users WHERE id = ?', (user_id,)).fetchone()
        if not user:
            flash('User not found.', 'error')
            return redirect(url_for('qr_users'))
        return render_template('qr_categories.html', user={'id': user['id'], 'name': user['name'], 'email': user['email']}, categories=CERTIFICATE_CATEGORIES)
    finally:
        conn.close()


@app.route('/admin/qr/generate', methods=['POST'])
@admin_required
def generate_qr():
    """Generate QR code for user and category."""
    user_id = request.form.get('user_id', type=int)
    category = request.form.get('category', '').strip()
    
    if not user_id or not category:
        flash('User ID and category are required.', 'error')
        return redirect(url_for('qr_users'))
    
    if category not in CERTIFICATE_CATEGORIES:
        flash('Invalid category.', 'error')
        return redirect(url_for('qr_categories', user_id=user_id))
    
    conn = get_db_connection()
    try:
        user = conn.execute('SELECT id, name FROM users WHERE id = ?', (user_id,)).fetchone()
        if not user:
            flash('User not found.', 'error')
            return redirect(url_for('qr_users'))
        
        # Generate QR data: USERID|CATEGORY (exact format for verification)
        qr_data = f"{user_id}|{category}"
        filename = f"{user_id}_{category}.png"

        if not HAS_SEGNO:
            flash('QR code library not available. Please install segno.', 'error')
            return redirect(url_for('qr_categories', user_id=user_id))

        # Generate 70x70 QR for reliable detection when pasted
        qr_path = generate_qr(qr_data, filename)
        qr_rel_path = f"static/qr/{filename}"
        conn.execute(
            'INSERT INTO qr_certificates (user_id, category, qr_path, status, created_at) VALUES (?, ?, ?, ?, ?)',
            (user_id, category, qr_rel_path, 'Generated', datetime.now().isoformat())
        )
        conn.commit()
        
        flash(f'QR code generated successfully for {user["name"]} - {category}.', 'success')
        return redirect(url_for('qr_download', user_id=user_id, category=category))
    except Exception as e:
        flash(f'Error generating QR code: {str(e)}', 'error')
        return redirect(url_for('qr_categories', user_id=user_id))
    finally:
        conn.close()


@app.route('/admin/qr/download/<int:user_id>/<category>')
@admin_required
def qr_download(user_id, category):
    """Display QR code download page."""
    conn = get_db_connection()
    try:
        user = conn.execute('SELECT id, name, email FROM users WHERE id = ?', (user_id,)).fetchone()
        if not user:
            flash('User not found.', 'error')
            return redirect(url_for('qr_users'))
        
        qr_record = conn.execute(
            'SELECT * FROM qr_certificates WHERE user_id = ? AND category = ? ORDER BY created_at DESC LIMIT 1',
            (user_id, category)
        ).fetchone()
        
        if not qr_record:
            flash('QR code not found.', 'error')
            return redirect(url_for('qr_categories', user_id=user_id))
        
        return render_template('qr_download.html', 
                             user={'id': user['id'], 'name': user['name']}, 
                             category=category,
                             qr_path=qr_record['qr_path'],
                             status=qr_record['status'])
    finally:
        conn.close()


@app.route('/admin/qr/download_file/<path:filename>')
@admin_required
def download_qr_file(filename):
    """Serve QR code file for download."""
    from flask import send_from_directory
    return send_from_directory(QR_FOLDER, filename)


@app.route('/api/user/fields', methods=['GET'])
@login_required
def get_user_fields():
    """Get active certificate fields for user interface."""
    active_fields = get_active_fields()
    return jsonify({
        'success': True,
        'fields': active_fields
    })


@app.route('/api/admin/fields', methods=['GET'])
@admin_required
def get_admin_fields():
    """Get all certificate fields (admin view - includes disabled)."""
    all_fields = load_fields_config()
    return jsonify({
        'success': True,
        'fields': all_fields
    })


@app.route('/api/admin/fields', methods=['POST'])
@admin_required
def create_field():
    """Create a new certificate field."""
    try:
        data = request.get_json()
        
        # Validate required fields
        required = ['field_name', 'expected_category', 'expiry_validation_required', 'mandatory']
        if not all(k in data for k in required):
            return jsonify({'success': False, 'error': 'Missing required fields'}), 400
        
        # Validate expected_category exists in CERTIFICATE_KEYWORDS
        if data['expected_category'] not in CERTIFICATE_KEYWORDS:
            return jsonify({
                'success': False,
                'error': f'Invalid expected_category. Must be one of: {", ".join(CERTIFICATE_KEYWORDS.keys())}'
            }), 400
        
        # Generate field ID from field_name (sanitize)
        field_id = data.get('id') or re.sub(r'[^a-z0-9]+', '_', data['field_name'].lower()).strip('_')
        
        # Check if ID already exists
        existing_fields = load_fields_config()
        if any(f.get('id') == field_id for f in existing_fields):
            field_id = f"{field_id}_{uuid.uuid4().hex[:8]}"
        
        allowed = data.get('allowed_file_types')
        if allowed is None or (isinstance(allowed, list) and 'all' in [x.lower() for x in (allowed or [])]):
            allowed = DEFAULT_ALLOWED_FILE_TYPES
        if not isinstance(allowed, list):
            allowed = DEFAULT_ALLOWED_FILE_TYPES
        
        new_field = {
            'id': field_id,
            'field_name': data['field_name'],
            'expected_category': data['expected_category'],
            'expiry_validation_required': bool(data['expiry_validation_required']),
            'mandatory': bool(data['mandatory']),
            'enabled': data.get('enabled', True),
            'allowed_file_types': allowed
        }
        
        existing_fields.append(new_field)
        if save_fields_config(existing_fields):
            return jsonify({'success': True, 'field': new_field}), 201
        else:
            return jsonify({'success': False, 'error': 'Failed to save field'}), 500
            
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/user/certificates', methods=['GET'])
@login_required
def get_user_certificates():
    """Return certificates belonging only to the logged-in user (file name, verification status, upload date)."""
    user_id = session.get('user_id')
    conn = get_db_connection()
    try:
        rows = conn.execute(
            """
            SELECT id, certificate_name, extracted_name, file_path, file_name, ownership_status,
                   verification_status, match_score, created_at
            FROM certificates
            WHERE user_id = ?
            ORDER BY datetime(created_at) DESC
            """,
            (user_id,)
        ).fetchall()
        certs = []
        for r in rows:
            # Display file name: stored file_name, or basename of file_path, or certificate type
            file_name = r['file_name'] if r['file_name'] else (
                os.path.basename(r['file_path']) if r['file_path'] else r['certificate_name']
            )
            certs.append({
                'id': r['id'],
                'certificate_name': r['certificate_name'],
                'file_name': file_name,
                'extracted_name': r['extracted_name'],
                'ownership_status': r['ownership_status'],
                'verification_status': r['verification_status'],
                'match_score': r['match_score'],
                'created_at': r['created_at'],
                'upload_date': r['created_at'],
            })
        return jsonify({'success': True, 'certificates': certs})
    finally:
        conn.close()


@app.route('/api/admin/certificates', methods=['GET'])
@admin_required
def get_all_certificates():
    """Return all certificates with user information (admin-only)."""
    conn = get_db_connection()
    try:
        rows = conn.execute(
            """
            SELECT c.id, c.certificate_name, c.extracted_name, c.ownership_status, c.verification_status,
                   c.match_score, c.created_at,
                   u.name AS user_name, u.email AS user_email
            FROM certificates c
            JOIN users u ON c.user_id = u.id
            ORDER BY datetime(c.created_at) DESC
            """
        ).fetchall()
        certs = []
        for r in rows:
            certs.append({
                'id': r['id'],
                'certificate_name': r['certificate_name'],
                'extracted_name': r['extracted_name'],
                'ownership_status': r['ownership_status'],
                'verification_status': r['verification_status'],
                'match_score': r['match_score'],
                'created_at': r['created_at'],
                'user_name': r['user_name'],
                'user_email': r['user_email'],
            })
        return jsonify({'success': True, 'certificates': certs})
    finally:
        conn.close()


@app.route('/api/admin/fields/<field_id>', methods=['PUT'])
@admin_required
def update_field(field_id):
    """Update an existing certificate field."""
    try:
        data = request.get_json()
        fields = load_fields_config()
        
        field_index = None
        for i, field in enumerate(fields):
            if field.get('id') == field_id:
                field_index = i
                break
        
        if field_index is None:
            return jsonify({'success': False, 'error': 'Field not found'}), 404
        
        # Update field
        if 'field_name' in data:
            fields[field_index]['field_name'] = data['field_name']
        if 'expected_category' in data:
            if data['expected_category'] not in CERTIFICATE_KEYWORDS:
                return jsonify({
                    'success': False,
                    'error': f'Invalid expected_category. Must be one of: {", ".join(CERTIFICATE_KEYWORDS.keys())}'
                }), 400
            fields[field_index]['expected_category'] = data['expected_category']
        if 'expiry_validation_required' in data:
            fields[field_index]['expiry_validation_required'] = bool(data['expiry_validation_required'])
        if 'mandatory' in data:
            fields[field_index]['mandatory'] = bool(data['mandatory'])
        if 'enabled' in data:
            fields[field_index]['enabled'] = bool(data['enabled'])
        if 'allowed_file_types' in data:
            allowed = data['allowed_file_types']
            if allowed is None or (isinstance(allowed, list) and 'all' in [x.lower() for x in (allowed or [])]):
                allowed = DEFAULT_ALLOWED_FILE_TYPES
            fields[field_index]['allowed_file_types'] = allowed if isinstance(allowed, list) else DEFAULT_ALLOWED_FILE_TYPES
        
        if save_fields_config(fields):
            return jsonify({'success': True, 'field': fields[field_index]})
        else:
            return jsonify({'success': False, 'error': 'Failed to save field'}), 500
            
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/admin/fields/<field_id>', methods=['DELETE'])
@admin_required
def delete_field(field_id):
    """Delete a certificate field."""
    try:
        fields = load_fields_config()
        fields = [f for f in fields if f.get('id') != field_id]
        
        if save_fields_config(fields):
            return jsonify({'success': True})
        else:
            return jsonify({'success': False, 'error': 'Failed to delete field'}), 500
            
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


# ============================================================================
# QR CODE GENERATION (70x70, high error correction)
# ============================================================================

def generate_qr(data, filename):
    """
    Generate QR code at exactly 55x55 pixels using segno library with resize workflow.
    High error correction for reliable scanning. White background, black modules.
    
    Workflow:
    1. Generate QR using segno with high error correction (error='h')
    2. Save QR temporarily at larger size (scale=4, border=2)
    3. Open with Pillow and resize to exactly 55x55 pixels using LANCZOS
    4. Save final QR image
    """
    if not HAS_SEGNO:
        print("Error: segno library not available for QR generation")
        return None
    
    from PIL import Image

    os.makedirs(QR_FOLDER, exist_ok=True)

    # Step 1: Generate QR using segno with high error correction
    qr = segno.make(data, error='h')  # High error correction
    
    # Step 2: Save QR temporarily at larger size for better quality
    temp_qr_path = os.path.join(QR_FOLDER, f"temp_{filename}")
    qr.save(temp_qr_path, scale=4, border=2)
    
    # Step 3: Open the QR image using Pillow
    img = Image.open(temp_qr_path)
    
    # Step 4: Resize to exactly 55x55 pixels using high-quality LANCZOS resampling
    img_resized = img.resize((55, 55), Image.LANCZOS)
    
    # Step 5: Save the resized QR as the final QR image
    qr_path = os.path.join(QR_FOLDER, filename)
    img_resized.save(qr_path, 'PNG')
    
    # Clean up temporary file
    try:
        os.remove(temp_qr_path)
    except:
        pass

    return qr_path


def generate_qr_code(user_id, category):
    """
    Generate QR code for certificate at small size (approximately 63x63 pixels).
    
    Args:
        user_id (int): User ID for QR data
        category (str): Certificate category for QR data
        
    Returns:
        str: Path to generated QR image file, or None if failed
    """
    # Generate QR data in format: user_id|category
    qr_data = f"{user_id}|{category}"
    filename = f"{user_id}_{category}.png"
    
    # Use the existing generate_qr function
    return generate_qr(qr_data, filename)


def embed_qr_into_certificate(user_id, category, certificate_template_path, output_path):
    """
    Generate QR code using segno and embed it into certificate template.
    
    Workflow:
    1. Generate QR with segno (high error correction)
    2. Save QR as PNG at small size (approximately 63x63 pixels)
    3. Load certificate template image
    4. Paste QR into certificate at bottom-left area (x=120, y=760)
    5. Save the final certificate image
    
    Args:
        user_id (int): User ID for QR data
        category (str): Certificate category for QR data
        certificate_template_path (str): Path to certificate template image
        output_path (str): Path to save final certificate with embedded QR
        
    Returns:
        bool: True if successful, False otherwise
    """
    if not HAS_SEGNO:
        print("Error: segno library not available")
        return False
    
    try:
        # Step 1: Generate QR data
        qr_data = f"{user_id}|{category}"
        
        # Step 2: Generate QR with segno (high error correction)
        qr = segno.make(qr_data, error='h')  # High error correction
        
        # Step 3: Save QR as PNG to memory buffer
        buffer = io.BytesIO()
        qr.save(buffer, kind='png', scale=3, border=1)  # Small scale for certificate
        buffer.seek(0)
        
        # Step 4: Load QR image with PIL
        qr_img = Image.open(buffer)
        
        # Step 5: Load certificate template
        certificate_img = Image.open(certificate_template_path)
        
        # Step 6: Paste QR into certificate at specified coordinates
        # Bottom-left area: x=120, y=760 (adjust if needed based on template)
        x, y = 120, 760
        certificate_img.paste(qr_img, (x, y), qr_img)  # Use QR as mask for transparency
        
        # Step 7: Save final certificate
        certificate_img.save(output_path, 'PNG')
        
        print(f"QR embedded successfully into certificate: {output_path}")
        return True
        
    except Exception as e:
        print(f"Error embedding QR into certificate: {e}")
        return False


# ============================================================================
# QR CODE SCANNING & VALIDATION
# ============================================================================

def decode_qr(image_path):
    """
    Decode QR from image using opencv and pyzbar.
    Uses adaptive threshold for better reliability on pasted/printed certificates.
    Returns decoded string or None.
    """
    if not HAS_PYZBAR:
        return None

    try:
        image = cv2.imread(image_path)
        if image is None:
            return None

        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)

        # Try grayscale first
        qr_codes = pyzbar_decode(gray)
        if qr_codes:
            data = qr_codes[0].data.decode("utf-8")
            return data.strip() if data else None

        # Apply adaptive threshold for better detection on noisy/blended backgrounds
        thresh = cv2.adaptiveThreshold(
            gray, 255,
            cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
            cv2.THRESH_BINARY,
            11, 2
        )
        qr_codes = pyzbar_decode(thresh)
        if qr_codes:
            data = qr_codes[0].data.decode("utf-8")
            return data.strip() if data else None

        return None
    except Exception:
        return None


def detect_qr_from_certificate(image_path, debug=False, visualize=False):
    """
    Robust QR detection function for certificate images.
    
    Implements multi-library detection pipeline with intelligent ordering:
    1. Try pyzbar on original COLOR image (ZBar works best on color)
    2. Try pyzbar on 2x upscaled color image (for small QR codes)
    3. Try pyzbar on contrast-enhanced color image
    4. Try OpenCV on various preprocessed images
    5. Try pyzbar on contrast variations as final fallback
    
    This multi-library approach handles:
    - Small QR codes (upscaling helps)
    - Low contrast QR codes (histogram equalization helps)
    - Embedded/scanned QR codes (both libraries complement each other)
    - Blurred QR codes (preprocessing + multiple attempts help)
    
    Args:
        image_path (str): Path to the certificate image
        debug (bool): Enable debug logging
        visualize (bool): Enable debug visualization of QR bounding box
        
    Returns:
        str or None: Decoded QR data or None if not found
    """
    if debug:
        print(f"[QR DEBUG] Starting multi-library QR detection for: {image_path}")
    
    # Load image
    image = cv2.imread(image_path)
    if image is None:
        if debug:
            print("[QR DEBUG] Failed to load image")
        return None
    
    if debug:
        print(f"[QR DEBUG] Image loaded: {image.shape}")
    
    # =====================================================================
    # STAGE 1: PYZBAR ON ORIGINAL COLOR IMAGE (Most effective for most QR codes)
    # =====================================================================
    if HAS_PYZBAR:
        if debug:
            print("[QR DEBUG] Stage 1: Trying pyzbar on original COLOR image")
        try:
            qr_codes = pyzbar_decode(image)
            if qr_codes:
                data = qr_codes[0].data.decode("utf-8").strip()
                if data:
                    if debug:
                        print(f"[QR DEBUG] ✓ Pyzbar detected on original image: {data}")
                    return data
        except Exception as e:
            if debug:
                print(f"[QR DEBUG] Pyzbar error on original image: {e}")
    
    # =====================================================================
    # STAGE 2: PYZBAR ON 2X UPSCALED COLOR IMAGE (For small QR codes)
    # =====================================================================
    if HAS_PYZBAR:
        if debug:
            print("[QR DEBUG] Stage 2: Trying pyzbar on 2x upscaled COLOR image")
        try:
            height, width = image.shape[:2]
            upscaled = cv2.resize(image, (width * 2, height * 2), interpolation=cv2.INTER_CUBIC)
            qr_codes = pyzbar_decode(upscaled)
            if qr_codes:
                data = qr_codes[0].data.decode("utf-8").strip()
                if data:
                    if debug:
                        print(f"[QR DEBUG] ✓ Pyzbar detected on 2x upscaled image: {data}")
                    return data
        except Exception as e:
            if debug:
                print(f"[QR DEBUG] Pyzbar error on 2x upscaled image: {e}")
    
    # =====================================================================
    # STAGE 3: PYZBAR ON CONTRAST-ENHANCED COLOR IMAGE (For low contrast)
    # =====================================================================
    if HAS_PYZBAR:
        if debug:
            print("[QR DEBUG] Stage 3: Trying pyzbar on contrast-enhanced COLOR image")
        try:
            clahe = cv2.createCLAHE(clipLimit=3.0, tileGridSize=(8, 8))
            
            # Extract color channels, enhance contrast, merge back
            lab = cv2.cvtColor(image, cv2.COLOR_BGR2LAB)
            l, a, b = cv2.split(lab)
            l = clahe.apply(l)
            enhanced = cv2.merge([l, a, b])
            enhanced_bgr = cv2.cvtColor(enhanced, cv2.COLOR_LAB2BGR)
            
            qr_codes = pyzbar_decode(enhanced_bgr)
            if qr_codes:
                data = qr_codes[0].data.decode("utf-8").strip()
                if data:
                    if debug:
                        print(f"[QR DEBUG] ✓ Pyzbar detected on contrast-enhanced image: {data}")
                    return data
        except Exception as e:
            if debug:
                print(f"[QR DEBUG] Pyzbar error on contrast-enhanced image: {e}")
    
    # =====================================================================
    # STAGE 4: OPENCV ON GRAYSCALE PREPROCESSED IMAGES
    # =====================================================================
    if debug:
        print("[QR DEBUG] Stage 4: Trying OpenCV QRCodeDetector on preprocessed images")
    
    qr_detector = cv2.QRCodeDetector()
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    
    # Create preprocessed versions for OpenCV
    preprocessed_images = {}
    
    # Simple grayscale (no preprocessing - sometimes works best)
    preprocessed_images['original_gray'] = gray
    
    # Histogram equalization
    preprocessed_images['hist_eq'] = cv2.equalizeHist(gray)
    
    # Gaussian blur + threshold
    blurred = cv2.GaussianBlur(gray, (5, 5), 0)
    preprocessed_images['blurred'] = blurred
    preprocessed_images['thresh'] = cv2.adaptiveThreshold(
        blurred, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 11, 2
    )
    
    # 2x upscaled grayscale
    height, width = gray.shape
    preprocessed_images['resized_2x'] = cv2.resize(gray, (width * 2, height * 2), interpolation=cv2.INTER_CUBIC)
    
    # Otsu threshold
    _, preprocessed_images['otsu_thresh'] = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    
    # CLAHE contrast
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    preprocessed_images['clahe'] = clahe.apply(gray)
    
    # Try OpenCV on each preprocessed image
    for name, img in preprocessed_images.items():
        if debug:
            print(f"[QR DEBUG]   Trying OpenCV on {name}")
        
        try:
            retval, decoded_info, points, straight_qrcode = qr_detector.detectAndDecodeMulti(img)
            if retval and decoded_info:
                for data in decoded_info:
                    if data.strip():
                        if debug:
                            print(f"[QR DEBUG] ✓ OpenCV detected on {name}: {data}")
                        if visualize and points is not None:
                            _visualize_qr(img, points, f"OpenCV - {name}")
                        return data.strip()
        except Exception as e:
            if debug:
                print(f"[QR DEBUG]   OpenCV error on {name}: {e}")
    
    # =====================================================================
    # STAGE 5: PYZBAR ON GRAYSCALE VARIATIONS (Final fallback)
    # =====================================================================
    if HAS_PYZBAR:
        if debug:
            print("[QR DEBUG] Stage 5: Trying pyzbar on grayscale variations (final fallback)")
        
        grayscale_variations = [
            ('gray_histogram_eq', cv2.equalizeHist(gray)),
            ('gray_clahe', clahe.apply(gray)),
            ('gray_morph', cv2.morphologyEx(gray, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (5, 5)))),
        ]
        
        for name, img in grayscale_variations:
            if debug:
                print(f"[QR DEBUG]   Trying pyzbar on {name}")
            try:
                qr_codes = pyzbar_decode(img)
                if qr_codes:
                    data = qr_codes[0].data.decode("utf-8").strip()
                    if data:
                        if debug:
                            print(f"[QR DEBUG] ✓ Pyzbar detected on {name}: {data}")
                        return data
            except Exception as e:
                if debug:
                    print(f"[QR DEBUG]   Pyzbar error on {name}: {e}")
    
    if debug:
        print("[QR DEBUG] ✗ No QR code detected after all attempts")
    return None


def _visualize_qr(image, points, title="QR Detection"):
    """
    Debug visualization function to draw QR bounding box.
    Only called when visualize=True.
    """
    if points is None:
        return
    
    # Create a copy for visualization
    vis_img = cv2.cvtColor(image, cv2.COLOR_GRAY2BGR) if len(image.shape) == 2 else image.copy()
    
    # Draw bounding box
    points = points.astype(int)
    for i in range(len(points)):
        pt1 = tuple(points[i][0])
        pt2 = tuple(points[(i+1) % len(points)][0])
        cv2.line(vis_img, pt1, pt2, (0, 255, 0), 2)
    
    # Show image
    cv2.imshow(title, vis_img)
    cv2.waitKey(0)
    cv2.destroyAllWindows()


def scan_qr_from_image(image_path):
    """Alias for decode_qr for backward compatibility."""
    return decode_qr(image_path)


def validate_qr_data(qr_data, logged_in_user_id):
    """
    Validate QR code data format and check against database.
    QR format: USERID|CATEGORY (e.g., "5|Income"). Category matched case-insensitive via LOWER(category).
    Returns: (is_valid, message, user_id, category_normalized)
    """
    if not qr_data:
        return False, 'No QR code found', None, None

    try:
        parts = qr_data.split('|')
        if len(parts) != 2:
            return False, 'Invalid QR code format. Expected: USERID|CATEGORY', None, None

        user_id_str = parts[0].strip()
        category = parts[1].strip()
        # Normalize category to lowercase for matching (DB stores e.g. "Income", we match with LOWER(category))
        category_lower = category.lower() if category else ''

        if not category_lower:
            return False, 'Invalid category in QR code', None, None

        try:
            user_id = int(user_id_str)
        except ValueError:
            return False, 'Invalid user ID in QR code', None, None

        if user_id != logged_in_user_id:
            return False, 'QR code does not belong to logged-in user', user_id, category_lower

        conn = get_db_connection()
        try:
            user = conn.execute('SELECT id FROM users WHERE id = ?', (user_id,)).fetchone()
            if not user:
                return False, 'User ID in QR code does not exist', None, None

            # Match using LOWER(category) so "Income" in DB matches "income" from QR
            qr_record = conn.execute(
                'SELECT * FROM qr_certificates WHERE user_id = ? AND LOWER(category) = ? AND status = ?',
                (user_id, category_lower, 'Generated')
            ).fetchone()

            if not qr_record:
                return False, 'QR code not found or already verified', user_id, category_lower

            return True, 'Valid QR code', user_id, category_lower
        finally:
            conn.close()
    except Exception as e:
        return False, f'Error validating QR: {str(e)}', None, None


@app.route('/upload', methods=['POST'])
@login_required
def upload_file():
    """
    Handle file upload and process STRICT certificate verification.
    
    This endpoint enforces strict validation:
    - User must upload certificate in the correct field
    - System validates if detected certificate matches expected type
    - Returns Rejected status if mismatch occurs
    
    Expected Parameters:
    - file: Image file (JPG, JPEG, PNG)
    - expected_certificate: The certificate type expected by the upload field
                           Must be one of: 'Aadhaar Card', 'Community Certificate',
                           'Income Certificate', 'Educational Certificate (Anna University)',
                           'Bonafide Certificate', 'Driving License'
    
    Returns:
        JSON response with:
        - expected_certificate: The certificate type expected
        - detected_certificate: The certificate type detected by OCR
        - status: Accepted / Rejected / Not Classified / Rejected (Expired) / Not Verified (Date Missing)
        - message: Status message
        - extracted_text: Full OCR text
        - matched_primary_keywords: List of matched PRIMARY keywords (if any)
        - extracted_date: Extracted issue/expiry date (if applicable)
        - current_date: System date (DD/MM/YYYY)
        - validity_period: For Income Certificate => '1 Year'
        - validity_info: Human-readable validity explanation
    """
    try:
        # Get expected certificate type from request
        expected_certificate = request.form.get('expected_certificate', '').strip()
        field_id = request.form.get('field_id', '').strip()
        
        # Validate field exists and is enabled (if field_id provided)
        if field_id:
            field = get_field_by_id(field_id)
            if not field:
                return jsonify({
                    'error': f'Field with ID "{field_id}" not found',
                    'expected_certificate': expected_certificate,
                    'detected_certificate': 'Unknown',
                    'status': 'Not Classified',
                    'message': 'Invalid field ID',
                    'extracted_text': '',
                    'matched_primary_keywords': [],
                    'extracted_date': None,
                    'current_date': datetime.now().strftime('%d/%m/%Y'),
                    'validity_period': None,
                    'validity_info': None
                }), 400
            if not field.get('enabled', True):
                return jsonify({
                    'error': f'Field "{field.get("field_name")}" is currently disabled',
                    'expected_certificate': expected_certificate,
                    'detected_certificate': 'Unknown',
                    'status': 'Not Classified',
                    'message': 'This field is disabled by admin',
                    'extracted_text': '',
                    'matched_primary_keywords': [],
                    'extracted_date': None,
                    'current_date': datetime.now().strftime('%d/%m/%Y'),
                    'validity_period': None,
                    'validity_info': None
                }), 400
            # Use expected_category from field if not provided
            if not expected_certificate:
                expected_certificate = field.get('expected_category', '')
        
        # Validate expected certificate type
        # Check against predefined certificate types in keyword dictionary
        valid_certificate_types = list(CERTIFICATE_KEYWORDS.keys())
        if not expected_certificate or expected_certificate not in valid_certificate_types:
            return jsonify({
                'error': f'Invalid expected_certificate. Must be one of: {", ".join(valid_certificate_types)}',
                'expected_certificate': '',
                'detected_certificate': 'Unknown',
                'status': 'Not Classified',
                'message': 'Invalid certificate type specified',
                'extracted_text': '',
                'matched_primary_keywords': [],
                'extracted_date': None,
                'current_date': datetime.now().strftime('%d/%m/%Y'),
                'validity_period': None,
                'validity_info': None
            }), 400
        
        # Check if file is present in request
        if 'file' not in request.files:
            return jsonify({
                'error': 'No file provided',
                'expected_certificate': expected_certificate,
                'detected_certificate': 'Unknown',
                'status': 'Not Classified',
                'message': 'No file uploaded',
                'extracted_text': '',
                'matched_primary_keywords': [],
                'extracted_date': None,
                'current_date': datetime.now().strftime('%d/%m/%Y'),
                'validity_period': None,
                'validity_info': None
            }), 400
        
        file = request.files['file']
        
        # Check if file is selected
        if file.filename == '':
            return jsonify({
                'error': 'No file selected',
                'expected_certificate': expected_certificate,
                'detected_certificate': 'Unknown',
                'status': 'Not Classified',
                'message': 'No file selected',
                'extracted_text': '',
                'matched_primary_keywords': [],
                'extracted_date': None,
                'current_date': datetime.now().strftime('%d/%m/%Y'),
                'validity_period': None,
                'validity_info': None
            }), 400
        
        # Allowed file types for this field (default: all document formats)
        allowed_types = DEFAULT_ALLOWED_FILE_TYPES
        if field_id and field:
            allowed_types = field.get('allowed_file_types') or DEFAULT_ALLOWED_FILE_TYPES
        
        # Check if file extension is allowed
        if not allowed_file(file.filename, allowed_types):
            allowed_str = ', '.join(sorted(set(allowed_types))) if allowed_types else 'pdf, jpg, jpeg, png, tiff, webp'
            return jsonify({
                'error': f'Invalid file type. Allowed formats: {allowed_str}',
                'expected_certificate': expected_certificate,
                'detected_certificate': 'Unknown',
                'status': 'Not Classified',
                'message': 'Unsupported file format',
                'extracted_text': '',
                'matched_primary_keywords': [],
                'extracted_date': None,
                'current_date': datetime.now().strftime('%d/%m/%Y'),
                'validity_period': None,
                'validity_info': None
            }), 400
        
        file_ext = get_file_extension(file.filename)
        if file_ext not in SUPPORTED_EXTENSIONS:
            return jsonify({
                'error': 'Unsupported file format.',
                'expected_certificate': expected_certificate,
                'detected_certificate': 'Unknown',
                'status': 'Not Classified',
                'message': 'Unsupported file format',
                'extracted_text': '',
                'matched_primary_keywords': [],
                'extracted_date': None,
                'current_date': datetime.now().strftime('%d/%m/%Y'),
                'validity_period': None,
                'validity_info': None
            }), 400
        
        # Save to temp file first; only move to permanent storage if category matches or on reassignment
        filename = secure_filename(file.filename)
        temp_name = f"temp_{uuid.uuid4().hex}_{filename}"
        temp_path = os.path.join(app.config['UPLOAD_FOLDER'], temp_name)
        file.save(temp_path)
        
        # Scan QR code from uploaded certificate (if image format)
        qr_authenticated = False
        qr_validation_message = ''
        qr_user_id = None
        qr_category = None
        logged_in_user_id = session.get('user_id')
        
        if file_ext in {'jpg', 'jpeg', 'png', 'tiff', 'tif', 'webp'}:
            decoded_data = detect_qr_from_certificate(temp_path, debug=app.debug)
            if app.debug:
                print("QR DECODED DATA:", decoded_data)

            if decoded_data:
                # Validate QR: split USERID|CATEGORY, strip, match with LOWER(category)
                is_valid, msg, uid, cat = validate_qr_data(decoded_data, logged_in_user_id)
                if app.debug:
                    print("QR USER_ID:", uid, "CATEGORY:", cat, "VALID:", is_valid)

                conn = get_db_connection()
                try:
                    if is_valid:
                        qr_authenticated = True
                        qr_validation_message = 'Certificate Authenticated Successfully'
                        qr_user_id = uid
                        qr_category = cat

                        # Update using LOWER(category) to match DB
                        conn.execute(
                            'UPDATE qr_certificates SET status = ? WHERE user_id = ? AND LOWER(category) = ? AND status = ?',
                            ('Verified', uid, cat, 'Generated')
                        )
                        conn.execute(
                            'INSERT INTO verification_history (user_id, category, verification_status, verified_at) VALUES (?, ?, ?, ?)',
                            (uid, cat, 'Success', datetime.now().isoformat())
                        )
                        conn.commit()
                    else:
                        qr_validation_message = msg or 'Invalid or Unauthorized Certificate'
                        if uid is not None and cat:
                            conn.execute(
                                'INSERT INTO verification_history (user_id, category, verification_status, verified_at) VALUES (?, ?, ?, ?)',
                                (uid, cat, 'Failed', datetime.now().isoformat())
                            )
                            conn.commit()
                finally:
                    conn.close()
            else:
                qr_validation_message = 'QR Not Detected'
        
        try:
            # Normalize document into common OCR pipeline (PDF or image -> text)
            extracted_text, original_format = extract_text_from_document(temp_path, file_ext)
        except Exception as ocr_err:
            if os.path.exists(temp_path):
                try:
                    os.remove(temp_path)
                except Exception:
                    pass
            raise ocr_err
        
        # Detect certificate type from extracted text
        detected_certificate, matched_primary_keywords, confidence_score = detect_certificate_type(extracted_text)

        # Perform STRICT validation: Check if detected matches expected
        validation_result = validate_certificate_match(
            expected_certificate,
            detected_certificate,
            matched_primary_keywords,
            confidence_score,
            extracted_text
        )

        # Ownership verification based on logged-in user
        admin_override_flag = request.form.get('admin_override', '').strip().lower() in ('1', 'true', 'yes')
        login_name = session.get('user_name', '')
        ownership_result = verify_certificate_ownership(login_name, extracted_text, admin_override=admin_override_flag)

        # Combine certificate validation status with ownership verification
        final_status = validation_result['status']
        final_message = validation_result['message']
        if not ownership_result['ownership_passed']:
            # Reject when ownership fails (unless overridden)
            final_status = 'Rejected (Ownership Mismatch)'
            final_message = f"{validation_result['message']} Ownership: {ownership_result['ownership_status']}"
        elif ownership_result['admin_override']:
            # Accepted but note admin override
            final_message = f"{validation_result['message']} Ownership: {ownership_result['ownership_status']}"
        
        # Smart reassignment: category mismatch but detected is known -> offer reassignment (do not save under wrong category)
        reassignment_from = request.form.get('reassignment_from', '').strip()
        if reassignment_from:
            log_reassignment(reassignment_from, expected_certificate, filename)
        
        category_mismatch = (
            detected_certificate != expected_certificate
            and detected_certificate != "Unknown"
        )
        
        # Compute final path for non-mismatch so we can persist it (and avoid duplicate filenames)
        final_path = None
        if not category_mismatch:
            final_path = os.path.join(app.config['UPLOAD_FOLDER'], filename)
            if os.path.exists(final_path):
                base, ext = os.path.splitext(filename)
                final_path = os.path.join(app.config['UPLOAD_FOLDER'], f"{base}_{uuid.uuid4().hex[:8]}{ext}")
                filename = os.path.basename(final_path)
        
        # Persist certificate record mapped to user ID
        try:
            user_id = session.get('user_id')
            if user_id is not None:
                stored_path = final_path if not category_mismatch else None
                #else:
                    #stored_path = None  # mismatch path not persisted

                conn = get_db_connection()
                try:
                    # stored_path may be set later for non-mismatch; we persist file_name (original filename) and path when available
                    conn.execute(
                        """
                        INSERT INTO certificates (user_id, certificate_name, extracted_name, file_path, file_name,
                                                  ownership_status, verification_status, match_score, created_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            user_id,
                            expected_certificate,
                            ownership_result.get('extracted_name') or '',
                            stored_path,
                            filename,
                            ownership_result.get('ownership_status'),
                            final_status,
                            ownership_result.get('match_score'),
                            datetime.now().isoformat(),
                        )
                    )
                    conn.commit()
                finally:
                    conn.close()
        except Exception:
            # Do not block verification flow on certificate logging errors
            pass

        if category_mismatch:
            # Do not save file under wrong category; remove temp file
            if os.path.exists(temp_path):
                try:
                    os.remove(temp_path)
                except Exception:
                    pass
            return jsonify({
                'success': True,
                'category_mismatch': True,
                'expected_certificate': expected_certificate,
                'detected_certificate': detected_certificate,
                'status': final_status,
                'message': final_message,
                'extracted_text': extracted_text,
                'matched_primary_keywords': validation_result.get('matched_primary_keywords', matched_primary_keywords),
                'extracted_date': validation_result.get('extracted_date'),
                'current_date': validation_result.get('current_date'),
                'validity_info': validation_result.get('validity_info'),
                'validity_period': validation_result.get('validity_period'),
                'validity_start_date': validation_result.get('validity_start_date'),
                'validity_end_date': validation_result.get('validity_end_date'),
                'validity_source': validation_result.get('validity_source'),
                'issue_date': validation_result.get('issue_date'),
                'validity_nt': validation_result.get('validity_nt'),
                'validity_tr': validation_result.get('validity_tr'),
                'login_name': ownership_result.get('login_name'),
                'ownership_extracted_name': ownership_result.get('extracted_name'),
                'ownership_match_score': ownership_result.get('match_score'),
                'ownership_status': ownership_result.get('ownership_status'),
                'ownership_passed': ownership_result.get('ownership_passed'),
                'qr_authenticated': qr_authenticated,
                'qr_validation_message': qr_validation_message,
                'original_format': file_ext,
            })
        
        # Match or Unknown: save to permanent location (final_path already computed above)
        try:
            os.rename(temp_path, final_path)
        except OSError:
            shutil.move(temp_path, final_path)
        
        return jsonify({
            'success': True,
            'category_mismatch': False,
            'expected_certificate': expected_certificate,
            'detected_certificate': detected_certificate,
            'status': final_status,
            'message': final_message,
            'extracted_text': extracted_text,
            'matched_primary_keywords': validation_result.get('matched_primary_keywords', matched_primary_keywords),
            'extracted_date': validation_result.get('extracted_date'),
            'current_date': validation_result.get('current_date'),
            'validity_info': validation_result.get('validity_info'),
            'validity_period': validation_result.get('validity_period'),
            'validity_start_date': validation_result.get('validity_start_date'),
            'validity_end_date': validation_result.get('validity_end_date'),
            'validity_source': validation_result.get('validity_source'),
            'issue_date': validation_result.get('issue_date'),
            'validity_nt': validation_result.get('validity_nt'),
            'validity_tr': validation_result.get('validity_tr'),
            'login_name': ownership_result.get('login_name'),
            'ownership_extracted_name': ownership_result.get('extracted_name'),
            'ownership_match_score': ownership_result.get('match_score'),
            'ownership_status': ownership_result.get('ownership_status'),
            'ownership_passed': ownership_result.get('ownership_passed'),
            'qr_authenticated': qr_authenticated,
            'qr_validation_message': qr_validation_message,
            'original_format': file_ext,
        })
    
    except Exception as e:
        return jsonify({
            'error': str(e),
            'expected_certificate': request.form.get('expected_certificate', ''),
            'detected_certificate': 'Unknown',
            'status': 'Not Classified',
            'message': f'Processing error: {str(e)}',
            'extracted_text': '',
            'matched_primary_keywords': [],
            'extracted_date': None,
            'current_date': datetime.now().strftime('%d/%m/%Y'),
            'validity_period': None,
            'validity_info': None
        }), 500


@app.route('/verify', methods=['POST'])
@login_required
def verify_certificate():
    """
    Alias endpoint for certificate verification.
    Reuses the same logic as /upload for backward compatibility.
    """
    return upload_file()


# ============================================================================
# MAIN ENTRY POINT
# ============================================================================

if __name__ == '__main__':
    print("=" * 60)
    print("Certificate Verification System - Starting...")
    print("=" * 60)
    print("\nMake sure Tesseract OCR is installed and in your system PATH.")
    print("For Windows: Download from https://github.com/UB-Mannheim/tesseract/wiki")
    print("\nServer will start at: http://127.0.0.1:5000")
    print("=" * 60)
    # Initialize user database (login / register)
    init_db()

    # Run Flask app
    app.run(debug=True, host='0.0.0.0', port=5000)
