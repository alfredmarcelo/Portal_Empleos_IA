import requests

API_KEY = "AIzaSyB3u3ZLOtZCZsALXd5Hc8b3wzlTJz1e50w"

# 1) Text Search: solo IDs (sin costo)
r = requests.post(
    "https://places.googleapis.com/v1/places:searchText",
    headers={"X-Goog-Api-Key": API_KEY, "X-Goog-FieldMask": "places.id"},
    json={"textQuery": "Alojard",
          "regionCode": "DO", "pageSize": 1},
)
lugares = r.json().get("places")
if lugares:
    place_id = lugares[0]["id"]

    # 2) Place Details: solo location (Essentials, 10,000 gratis/mes)
    r = requests.get(
        f"https://places.googleapis.com/v1/places/{place_id}",
        headers={"X-Goog-Api-Key": API_KEY, "X-Goog-FieldMask": "location"},
    )
    print(r.json()["location"])  # {"latitude": ..., "longitude": ...}