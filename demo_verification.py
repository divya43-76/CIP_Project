#!/usr/bin/env python3
"""
Quick demonstration of the improved ownership verification system.
Shows before and after behavior.
"""

import sys
import os
sys.path.append(os.path.dirname(os.path.abspath(__file__)))

from app import verify_certificate_ownership, search_name_in_text

def demo():
    """Demonstrate the improved ownership verification."""
    
    print("=" * 70)
    print("CERTIFICATE OWNERSHIP VERIFICATION - DEMONSTRATION")
    print("=" * 70)
    print()
    
    # Example 1: Direct name search works (even without structured extraction)
    print("EXAMPLE 1: Name embedded in certificate text")
    print("-" * 70)
    user_name = "Rohini C G"
    ocr_text = """
    INCOME CERTIFICATE
    
    This is to certify that Rohini C G, daughter of Rajesh Kumar,
    residing at Address, has an annual income below Rs. 1,00,000.
    
    Issued by: District Collector
    Date: 2026-03-09
    """
    
    result = verify_certificate_ownership(user_name, ocr_text)
    
    print(f"Logged-in User: {result['login_name']}")
    print(f"Name Similarity: {result['match_score']:.1%}")
    print(f"Ownership Status: {result['ownership_status']}")
    print(f"Verification Result: {'✓ PASSED' if result['ownership_passed'] else '✗ FAILED'}")
    print()
    
    # Example 2: Name not found
    print("EXAMPLE 2: Name not in certificate")
    print("-" * 70)
    user_name = "Priya Singh"
    ocr_text = """
    COMMUNITY CERTIFICATE
    
    This is to certify that Rajesh Kumar, son of Kumar,
    belongs to Scheduled Caste category.
    
    Issued by: Tahsildar
    Date: 2026-03-09
    """
    
    result = verify_certificate_ownership(user_name, ocr_text)
    
    print(f"Logged-in User: {result['login_name']}")
    print(f"Name Similarity: {result['match_score']:.1%}")
    print(f"Ownership Status: {result['ownership_status']}")
    print(f"Verification Result: {'✓ PASSED' if result['ownership_passed'] else '✗ FAILED'}")
    print()
    
    # Example 3: Partial match (shows threshold behavior)
    print("EXAMPLE 3: Name with OCR error (minor)")
    print("-" * 70)
    user_name = "Rohini C G"
    ocr_text = """
    This certifies that Rohini CG (missing space due to OCR)
    is eligible for housing assistance.
    """
    
    result = verify_certificate_ownership(user_name, ocr_text)
    
    print(f"Logged-in User: {result['login_name']}")
    print(f"Name Similarity: {result['match_score']:.1%}")
    print(f"Ownership Status: {result['ownership_status']}")
    print(f"Verification Result: {'✓ PASSED' if result['ownership_passed'] else '✗ FAILED'}")
    print()
    
    # Show the direct search function
    print("EXAMPLE 4: Direct name search function")
    print("-" * 70)
    test_cases = [
        ("John Smith", "This certificate is for John Smith, resident of..."),
        ("John Smith", "Certificate holder: John"),
        ("John Smith", "Different Person listed here"),
    ]
    
    for name, text in test_cases:
        similarity = search_name_in_text(name, text)
        print(f"Name: {name}")
        print(f"Text: {text[:50]}...")
        print(f"Similarity: {similarity:.1%}")
        print(f"Match: {'✓ YES' if similarity >= 0.85 else '✗ NO'}")
        print()
    
    # Summary
    print("=" * 70)
    print("KEY IMPROVEMENTS")
    print("=" * 70)
    print("✓ No longer requires specific name field extraction")
    print("✓ Searches user name anywhere in OCR text")
    print("✓ Handles OCR errors gracefully (85% threshold)")
    print("✓ More reliable for government certificates with varying formats")
    print("✓ Simplified output (removed unreliable 'extracted_name' field)")
    print()

if __name__ == '__main__':
    demo()
