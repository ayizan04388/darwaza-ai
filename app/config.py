import os

from dotenv import load_dotenv

load_dotenv()


def number(name: str, default: int) -> int:
    return int(os.getenv(name) or default)


ON_RENDER = os.getenv("RENDER") == "true"  # Render khud set karta hai
DATABASE_URL = os.getenv("DATABASE_URL", "")  # khaali ho to laptop wali SQLite file
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")

# Har key ki hadd
PER_MINUTE = number("PER_MINUTE", 10)
REQUESTS_PER_DAY = number("REQUESTS_PER_DAY", 50)
TOKENS_PER_DAY = number("TOKENS_PER_DAY", 30_000)
KEY_DAYS = number("KEY_DAYS", 7)  # trial key itne din chalti hai

# Sabki milakar hadd, taaki free quota bacha rahe
KEYS_PER_VISITOR = number("KEYS_PER_VISITOR", 3)  # ek din mein
REQUESTS_EVERYONE = number("REQUESTS_EVERYONE", 300)  # ek din mein
AT_ONCE = number("AT_ONCE", 5)

# Galat key baar baar daalne wale ko rokna
WRONG_KEYS = 5
LOCK_HOURS = 3

KEEP_DAYS = 30  # hisaab itne din rakha jata hai

if not GEMINI_API_KEY:
    raise RuntimeError("GEMINI_API_KEY nahi mili (.env ya Render ke Environment mein daaliye)")
if ON_RENDER and not DATABASE_URL:
    raise RuntimeError("Render par DATABASE_URL zaroori hai, warna data mit jayega")
