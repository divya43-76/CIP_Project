from app import extract_matched_name_from_ocr

print(extract_matched_name_from_ocr('Rohini C G','Certificate holder is Roh'))
print(extract_matched_name_from_ocr('Rohini C G','Certificate holder is not Rohini'))
print(extract_matched_name_from_ocr('Rohini C G','Certificate is for Rohini C'))
