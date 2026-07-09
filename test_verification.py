#!/usr/bin/env python3
"""
Test script for the improved certificate verification system.
Tests name extraction and fuzzy matching functionality.
"""

import sys
import os
from datetime import datetime
sys.path.append(os.path.dirname(os.path.abspath(__file__)))

from app import extract_matched_name_from_ocr, verify_certificate_ownership

def test_name_extraction():
    """Test certificate holder name extraction from OCR text."""
    print("Testing Name Extraction from OCR Text")
    print("=" * 70)

    test_cases = [
        {
            'name': 'Rohini C G',
            'text': 'Name: Rohini C G\nThis is to certify that Rohini C G is eligible for income certificate.',
            'expected_name': True,  # Should extract name
            'expected_min_score': 0.80,
            'description': 'Name appears in text'
        },
        {
            'name': 'Priya Kumar',
            'text': 'Name of the Applicant: Priya Kumar\nCertified that Priya Kumar belongs to backward class.',
            'expected_name': True,
            'expected_min_score': 0.80,
            'description': 'Name with context'
        },
        {
            'name': 'Rajesh M',
            'text': 'This is to certify that Rajesh M has annual income below poverty line.',
            'expected_name': True,
            'expected_min_score': 0.80,
            'description': 'Name embedded in sentence'
        },
        {
            'name': 'Rohini C G',
            'text': 'Certificate for different person. No match here.',
            'expected_name': False,
            'expected_max_score': 0.70,
            'description': 'Name not in certificate'
        },
        {
            'name': 'John Smith',
            'text': 'John S (OCR error missing part of name) issued this certificate',
            'expected_name': True,
            'expected_min_score': 0.60,
            'description': 'Name with OCR error'
        }
    ]

    for i, case in enumerate(test_cases, 1):
        extracted_name, similarity = extract_matched_name_from_ocr(case['name'], case['text'])

        if case['expected_name']:
            passed = extracted_name is not None and similarity >= case.get('expected_min_score', 0.60)
        else:
            passed = extracted_name is None or similarity <= case.get('expected_max_score', 0.70)

        status = "✓ PASS" if passed else "✗ FAIL"
        print(f"Test {i}: {status}")
        print(f"  Description: {case['description']}")
        print(f"  Name to find: {case['name']}")
        print(f"  Extracted: {extracted_name}")
        print(f"  Similarity: {similarity:.3f}")
        print()

def test_ownership_verification():
    """Test complete ownership verification with name extraction."""
    print("Testing Ownership Verification with Name Extraction")
    print("=" * 70)

    test_cases = [
        {
            'user': 'Rohini C G',
            'ocr_text': 'Name: Rohini C G\nThis is to certify that Rohini C G is eligible for income certificate.',
            'expected_passed': True,
            'expected_extracted': 'Rohini C G',
            'description': 'Direct name match'
        },
        {
            'user': 'Priya Kumar',
            'text': 'Certified that Priya Kumar belongs to backward class community.',
            'expected_passed': True,
            'expected_extracted': 'Priya Kumar',
            'description': 'Name found in certificate'
        },
        {
            'user': 'Rohini C G',
            'ocr_text': 'Certificate issued to someone else for housing assistance.',
            'expected_passed': False,
            'expected_extracted': 'Not Detected',
            'description': 'Name not in certificate'
        },
        {
            'user': 'Rajesh M',
            'ocr_text': 'Income Certificate\nThis certifies that Rajesh M has annual income below poverty line.',
            'expected_passed': True,
            'expected_extracted': 'Rajesh M',
            'description': 'Name in certificate text'
        },
        {
            'user': 'Rohini C G',
            'ocr_text': 'Name: Rohini CG (OCR dropped space)',
            'expected_passed': True,
            'expected_extracted': 'Rohini C G',
            'description': 'OCR error but above 60% threshold should display login name'
        },
        {
            'user': 'Test User',
            'ocr_text': '',
            'expected_passed': False,
            'expected_extracted': 'Not Detected',
            'description': 'Empty OCR text'
        }
    ]

    for i, case in enumerate(test_cases, 1):
        # Handle both 'text' and 'ocr_text' keys for compatibility
        ocr_text = case.get('ocr_text') or case.get('text', '')
        
        result = verify_certificate_ownership(case['user'], ocr_text)

        passed = result['ownership_passed']
        extracted = result['extracted_name']
        similarity = result['match_score']

        test_passed = (passed == case['expected_passed'] and 
                      extracted == case.get('expected_extracted', 'Not Detected'))

        test_status = "✓ PASS" if test_passed else "✗ FAIL"
        print(f"Test {i}: {test_status}")
        print(f"  Description: {case['description']}")
        print(f"  User: {case['user']}")
        print(f"  Extracted Name: {extracted}")
        print(f"  Similarity: {similarity:.1%}")
        print(f"  Ownership Passed: {passed}")
        print(f"  Status: {result['ownership_status']}")
        print()

def test_threshold():
    """Test the 60% token similarity threshold behavior."""
    print("Testing 60% Similarity Threshold")
    print("=" * 70)

    test_cases = [
        {
            'name': 'Rohini C G',
            'text': 'Rohini C G is issued this certificate.',
            'expected_passed': True,
            'description': 'Exact match (100%)'
        },
        {
            'name': 'Rohini C G',
            'text': 'Rohini CG is issued this certificate.',  # Missing space
            'expected_passed': True,
            'description': 'Minor OCR error (should be ≥60%)'
        },
        {
            'name': 'Rohini C G',
            'text': 'Certificate holder is Roh',  # Very low similarity (~50%)
            'expected_passed': False,
            'description': 'Insufficient match (<60%)'
        },
    ]

    for i, case in enumerate(test_cases, 1):
        result = verify_certificate_ownership(case['name'], case['text'])
        passed = result['ownership_passed']
        extracted = result['extracted_name']
        similarity = result['match_score']

        test_passed = passed == case['expected_passed']
        test_status = "✓ PASS" if test_passed else "✗ FAIL"

        print(f"Test {i}: {test_status}")
        print(f"  Description: {case['description']}")
        print(f"  Extracted Name: {extracted}")
        print(f"  Similarity: {similarity:.1%}")
        print(f"  Verification Passed: {passed}")
        print(f"  Expected: {case['expected_passed']}")
        print()



def test_date_correction():
    """Ensure OCR years like 1033/1034 are corrected to 2023/2024."""
    print("Testing OCR Date Correction")
    print("=" * 70)

    from app import extract_date_from_text

    cases = [
        {
            'text': 'Expiry Date: 10-05-1033',
            'cert_type': 'Driving License',
            'expected_year': 2023
        },
        {
            'text': 'Issued on 01/01/1034',
            'cert_type': 'Income Certificate',
            'expected_year': 2024
        },
    ]

    for i, case in enumerate(cases, 1):
        info, date_str, dt_type = extract_date_from_text(case['text'], case['cert_type'])
        year = None
        if isinstance(info, dict):
            # may return single datetime under 'expiry_date' or similar
            date_obj = info.get('expiry_date') or info.get('start_date') or info.get('end_date') or info
            if isinstance(date_obj, datetime):
                year = date_obj.year
        elif isinstance(info, datetime):
            year = info.year

        status = "✓ PASS" if year == case['expected_year'] else "✗ FAIL"
        print(f"Test {i}: {status}")
        print(f"  Text: {case['text']}")
        print(f"  Parsed Year: {year}")
        print(f"  Expected Year: {case['expected_year']}\n")

    print("Date correction tests completed!\n")


if __name__ == '__main__':
    print("Certificate Verification System - Test Suite")
    print("=" * 70)
    print()

    test_name_extraction()
    test_ownership_verification()
    test_threshold()
    test_date_correction()

    print("Test suite completed!")