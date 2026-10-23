import httpx
import io
from pypdf import PdfReader

url = "https://rsmcnewdelhi.imd.gov.in/uploads/archive/2/2_fa3935_Tropical_Weather_Outlook_based_on_0300_UTC_of_10.09.2026.pdf"
r = httpx.get(url, verify=False, timeout=10.0)
reader = PdfReader(io.BytesIO(r.content))
full_text = ""
for page in reader.pages:
    full_text += page.extract_text() + "\n"

# Replace non-ascii chars for safe printing
print(full_text.encode('ascii', errors='replace').decode('ascii'))
