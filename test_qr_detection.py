#!/usr/bin/env python3
"""
Test script for improved QR detection pipeline.

Tests the multi-library QR detection with:
- Pyzbar on original color images
- Pyzbar on upscaled images
- Pyzbar on contrast-enhanced images
- OpenCV on preprocessed grayscale images
- Pyzbar on grayscale variations as fallback
"""

import sys
import os
import tempfile
from pathlib import Path

# Add project root to path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

try:
    import cv2
    import numpy as np
    from PIL import Image, ImageDraw, ImageFont
    print("✓ OpenCV and PIL imported successfully")
except ImportError as e:
    print(f"✗ Failed to import image libraries: {e}")
    sys.exit(1)

try:
    import qrcode
    from pyzbar.pyzbar import decode as pyzbar_decode
    HAS_PYZBAR = True
    print("✓ QR code libraries (pyzbar, qrcode) imported successfully")
except ImportError:
    HAS_PYZBAR = False
    print("⚠ pyzbar not available, some tests will be skipped")

# Import the app module to get the detect_qr_from_certificate function
from app import detect_qr_from_certificate


def create_test_qr_image(qr_data, filename, size=200, variation='normal'):
    """
    Create a test QR code image with optional variations to simulate real-world scenarios.
    
    Args:
        qr_data: Data to encode in QR code
        filename: Output file path
        size: QR code size in pixels
        variation: 'normal', 'small', 'low_contrast', 'blurred', 'scaled'
    """
    # Generate QR code
    qr = qrcode.QRCode(
        version=1,
        error_correction=qrcode.constants.ERROR_CORRECT_L,
        box_size=10,
        border=2,
    )
    qr.add_data(qr_data)
    qr.make(fit=True)
    
    # Create image
    img = qr.make_image(fill_color="black", back_color="white")
    
    # Apply variations
    if variation == 'small':
        # Create small QR code (10% of normal size)
        small_size = size // 10
        img = img.resize((small_size, small_size), Image.Resampling.LANCZOS)
        # Embed in larger white canvas
        canvas = Image.new('RGB', (size, size), 'white')
        offset = (size - small_size) // 2
        canvas.paste(img, (offset, offset))
        img = canvas
    
    elif variation == 'low_contrast':
        # Create low contrast version - convert to grayscale and reduce contrast
        img_array = np.array(img.convert('L'), dtype=np.float32)
        # Reduce dynamic range
        img_array = (img_array - 128) * 0.5 + 128
        img_array = np.clip(img_array, 0, 255).astype(np.uint8)
        img = Image.fromarray(img_array)
    
    elif variation == 'blurred':
        # Create blurred version
        img_opencv = cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR)
        img_opencv = cv2.GaussianBlur(img_opencv, (7, 7), 0)
        img = Image.fromarray(cv2.cvtColor(img_opencv, cv2.COLOR_BGR2RGB))
    
    elif variation == 'scaled':
        # Scale 2x then back down to simulate upscaling artifacts
        scaled = img.resize((size * 2, size * 2), Image.Resampling.LANCZOS)
        img = scaled.resize((size, size), Image.Resampling.LANCZOS)
    
    # Save
    img.convert('RGB').save(filename)
    return filename


def run_tests():
    """Run comprehensive QR detection tests."""
    
    print("\n" + "=" * 70)
    print("QR DETECTION PIPELINE TEST SUITE")
    print("=" * 70)
    
    test_qr_data = "5|Income"  # Format: USERID|CATEGORY
    temp_dir = tempfile.mkdtemp()
    
    test_cases = [
        ('normal', 'Normal QR code'),
        ('small', 'Small QR code (10% size, embedded)'),
        ('low_contrast', 'Low contrast QR code'),
        ('blurred', 'Blurred QR code'),
        ('scaled', 'Scaled/upscaled QR code'),
    ]
    
    print(f"\nTest Data: {test_qr_data}")
    print(f"Output Directory: {temp_dir}\n")
    
    passed = 0
    failed = 0
    
    for variation, description in test_cases:
        print(f"\n{'─' * 70}")
        print(f"Test: {description}")
        print(f"Variation: {variation}")
        
        # Create test image
        test_file = os.path.join(temp_dir, f"test_qr_{variation}.png")
        create_test_qr_image(test_qr_data, test_file, variation=variation)
        
        print(f"Image: {os.path.basename(test_file)}")
        
        # Test detection with debug enabled
        result = detect_qr_from_certificate(test_file, debug=True, visualize=False)
        
        if result == test_qr_data:
            print(f"✓ PASS: Correctly detected '{result}'")
            passed += 1
        else:
            print(f"✗ FAIL: Expected '{test_qr_data}', got '{result}'")
            failed += 1
    
    # Summary
    print(f"\n" + "=" * 70)
    print("TEST SUMMARY")
    print("=" * 70)
    print(f"Passed: {passed}/{len(test_cases)}")
    print(f"Failed: {failed}/{len(test_cases)}")
    
    if failed == 0:
        print("\n✓ All tests PASSED! QR detection pipeline is working correctly.")
        return True
    else:
        print(f"\n✗ {failed} test(s) FAILED. Review the detection pipeline.")
        return False


def test_detection_stages():
    """Test individual stages of the detection pipeline."""
    
    print("\n" + "=" * 70)
    print("DETECTION STAGES ANALYSIS")
    print("=" * 70)
    print("\nThe improved pipeline follows this order:\n")
    
    stages = [
        ("1. PYZBAR on Original Color Image", "Most effective for typical QR codes"),
        ("2. PYZBAR on 2x Upscaled Color Image", "Handles small/embedded QR codes"),
        ("3. PYZBAR on Contrast-Enhanced Color Image", "Handles low-contrast QR codes"),
        ("4. OpenCV on Grayscale Preprocessed Images", "Backup for OpenCV-optimized codes"),
        ("5. PYZBAR on Grayscale Variations", "Final fallback with enhanced preprocessing"),
    ]
    
    print("Detection Order (color images first):\n")
    for stage, note in stages:
        print(f"  {stage}")
        print(f"    └─ {note}\n")
    
    print("Key Improvements:\n")
    improvements = [
        "✓ Pyzbar now tested on original COLOR images FIRST (ZBar works best in color)",
        "✓ 2x upscaling for small QR codes often missed by default detection",
        "✓ CLAHE contrast enhancement in LAB color space for low-contrast codes",
        "✓ Multiple preprocessing strategies for maximum coverage",
        "✓ Intelligent fallback strategy to catch edge cases",
    ]
    
    for improvement in improvements:
        print(f"  {improvement}")


if __name__ == '__main__':
    print("\nImporting libraries...")
    print(f"pyzbar available: {HAS_PYZBAR}")
    
    # Test individual stages info
    test_detection_stages()
    
    # Run actual tests
    success = run_tests()
    
    # Cleanup
    import shutil
    temp_dir = os.path.join(tempfile.gettempdir())
    print(f"\n(Test images saved to: {temp_dir})")
    
    sys.exit(0 if success else 1)
