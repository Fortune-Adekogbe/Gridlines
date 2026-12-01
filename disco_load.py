from datetime import datetime
import requests
from bs4 import BeautifulSoup
from db_setup import *

def scrape_disco_load_profile() -> dict[str, float]:
    """Return each company's load allocation in MW, including the published total."""
    response = requests.get("https://www.niggrid.org/DisCoLoadProfile", timeout=15)
    response.raise_for_status()
    soup = BeautifulSoup(response.text, "html.parser")

    for table in soup.find_all("table"):
        headers = [cell.get_text(strip=True) for cell in table.find_all("th")]
        if headers != ["Company", "Load Allocation (MW)"]:
            continue

        allocations = {}
        for row in table.find_all("tr"):
            cells = row.find_all("td", recursive=False)
            if len(cells) == 2:
                company, load = (cell.get_text(strip=True) for cell in cells)
                allocations[company.rstrip(":")] = float(load.replace(",", ""))
        try:
            # extract date and time
            date_str = soup.find("span", attrs={"class": "stats"}).get_text(strip=True).lstrip("Data as at ")
            date_str = " ".join(date_str.split())
            date_obj = datetime.strptime(date_str, "%d/%m/%Y %H:%M:%S")
        except:
            raise ValueError("Could not extract date and time.")
        return {"date": str(date_obj.date()), "time": str(date_obj.time()), "allocations": allocations}

    raise ValueError("Could not find the DisCo load allocation table.")

load_profile = scrape_disco_load_profile()
# result = db.loadbearers.insert_one(load_profile)
result = db.loadbearers.update_one(
    {"date": load_profile["date"], "time": load_profile["time"]},
    {"$set": load_profile},
    upsert=True,
)

print(result)
print("Done.")
