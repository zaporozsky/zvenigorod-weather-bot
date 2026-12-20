import os
import urllib.request
import json
import asyncio
import urllib.parse
import urllib.request
import json
import ssl
import certifi
import random
from weather_photo_selector import select_weather_photo
from datetime import datetime

from telegram import Bot
from telegram.error import BadRequest, Forbidden, InvalidToken, NetworkError, RetryAfter, TimedOut
from weather_advice import generate_weather_advice



CHANNEL_ID = -1004382412226
NEWS_CHANNEL_ID = "@svoi_novosti_zvenigorod"
# Звенигород, Московская область
CITY = "Звенигород"
LOCATION = "55.7352,36.8553"
GREETING_ICONS = [
    "☀️",
    "🌼",
    "❤️",
    "💚",
    "🩵",
    "🧡",
    "💜",
    "🙌",
]

PHOTO_DIR = "photos"

PHOTO_SCENARIOS = {
    "sunny_warm": "sunny_warm",
    "cloudy_comfortable": "cloudy_comfortable",
    "rainy": "rainy",
    "small_rain_possible": "small_rain_possible",
    "snowy": "snowy",
    "fog": "fog",
    "cold": "cold",
    "strong_wind": "strong_wind",
    "sharp_cooling": "cold",
    "sharp_warming": "sunny_warm",
    "unusually_warm": "sunny_warm",
    "ordinary_calm": "cloudy_comfortable",
    "very_cold": "cold",
}

def format_time_24(time):
    return datetime.strptime(time, "%I:%M %p").strftime("%H:%M")

def get_weather(days=1):
    params = urllib.parse.urlencode({
        "key": WEATHER_API_KEY,
        "q": LOCATION,
        "days": days,
        "lang": "ru",
    })

    url = "https://api.weatherapi.com/v1/forecast.json?" + params

    with urllib.request.urlopen(url) as response:
        return json.load(response)

    url = "https://api.weatherapi.com/v1/forecast.json?" + params

    with urllib.request.urlopen(url) as response:
        return json.load(response)


def analyze_rain(forecast):
    hourly = forecast["hourly"]

    # Считаем час дождевым, если прогнозируются заметные осадки
    # или WeatherAPI явно указывает, что в этот час будет дождь.
    rain_hours = []

    for hour in hourly:
        is_rain = (
            hour["precip_mm"] > 0.1
            or hour["will_it_rain"] == 1
        )

        if is_rain:
            rain_hours.append(hour)

    # Если дождя нет
    if not rain_hours:
        return {
            "rain_hours": 0,
            "episodes": 0,
            "max_precip_mm": 0.0,
            "max_precip_time": None,
            "duration": "none",
            "pattern": "none",
        }

    # Максимальная интенсивность дождя
    max_rain_hour = max(
        rain_hours,
        key=lambda hour: hour["precip_mm"]
    )

    max_precip_mm = max_rain_hour["precip_mm"]
    max_precip_time = max_rain_hour["time"]

    # Определяем отдельные эпизоды дождя.
    # Новый эпизод начинается, если между дождевыми часами
    # есть хотя бы один сухой час.
    rain_times = {
        hour["time"] for hour in rain_hours
    }

    from datetime import datetime, timedelta

    episodes = 0
    previous_time = None

    for hour in rain_hours:
        current_time = datetime.strptime(
            hour["time"],
            "%Y-%m-%d %H:%M"
        )

        if (
            previous_time is None
            or current_time - previous_time > timedelta(hours=1)
        ):
            episodes += 1

        previous_time = current_time

    # Определяем продолжительность
    rain_hour_count = len(rain_hours)

    if rain_hour_count <= 1:
        duration = "short"
    elif rain_hour_count <= 3:
        duration = "intermittent"
    elif rain_hour_count <= 7:
        duration = "prolonged"
    else:
        duration = "most_of_day"

    # Определяем, в какое время суток дождь наиболее вероятен
    periods = {
        "morning": 0,      # 06:00–09:59
        "daytime": 0,      # 10:00–13:59
        "afternoon": 0,    # 14:00–17:59
        "evening": 0,      # 18:00–21:59
        "night": 0,        # остальные часы
    }

    for hour in rain_hours:
        hour_number = int(hour["time"][11:13])

        if 6 <= hour_number < 10:
            periods["morning"] += 1
        elif 10 <= hour_number < 14:
            periods["daytime"] += 1
        elif 14 <= hour_number < 18:
            periods["afternoon"] += 1
        elif 18 <= hour_number < 22:
            periods["evening"] += 1
        else:
            periods["night"] += 1

    pattern = max(periods, key=periods.get)

    # Если дождь распределён достаточно равномерно в течение дня,
    # считаем его характером "all_day".
    daytime_hours = (
        periods["morning"]
        + periods["daytime"]
        + periods["afternoon"]
        + periods["evening"]
    )

    active_periods = sum(
        1 for period in (
            "morning",
            "daytime",
            "afternoon",
            "evening",
        )
        if periods[period] > 0
    )

    if daytime_hours >= 6 and active_periods >= 3:
        pattern = "all_day"

    return {
        "rain_hours": rain_hour_count,
        "episodes": episodes,
        "max_precip_mm": max_precip_mm,
        "max_precip_time": max_precip_time,
        "duration": duration,
        "pattern": pattern,
    }

def get_temperature_level(temp_min, temp_max):
    # Для определения характера дня используем максимальную температуру.
    temp = temp_max

    if temp < -20:
        return "severe_frost"
    elif temp < -15:
        return "strong_frost"
    elif temp < -10:
        return "very_cold"
    elif temp < -5:
        return "cold"
    elif temp < 5:
        return "cool"
    elif temp < 10:
        return "autumn_cool"
    elif temp < 18:
        return "moderate"
    elif temp < 25:
        return "warm"
    elif temp < 30:
        return "hot"
    else:
        return "very_hot"

def analyze_temperature_change(forecast):
    hourly = forecast["hourly"]

    if len(hourly) < 2:
        return "none"

    for i in range(len(hourly)):
        current_time = datetime.strptime(
            hourly[i]["time"],
            "%Y-%m-%d %H:%M"
        )

        current_temp = hourly[i]["temp_c"]

        for j in range(i):
            previous_time = datetime.strptime(
                hourly[j]["time"],
                "%Y-%m-%d %H:%M"
            )

            time_difference = current_time - previous_time

            if time_difference.total_seconds() == 6 * 60 * 60:
                previous_temp = hourly[j]["temp_c"]
                temperature_change = current_temp - previous_temp

                if temperature_change > 15:
                    return "sharp_warming"

                if temperature_change < -15:
                    return "sharp_cooling"

    return "none"

def get_precipitation_probability_text(probability, precipitation_type):
    if precipitation_type == "snow":
        if probability <= 10:
            return "Снега не предвидится"
        elif probability <= 30:
            return "Снега, скорее всего, не будет"
        elif probability <= 50:
            return "Возможно, пойдет снег"
        elif probability <= 70:
            return "Скорее всего, пойдет снег"
        elif probability <= 90:
            return "Наверняка выпадет снег"
        else:
            return "Пойдет снег"

    else:
        if probability <= 10:
            return "Дождя не предвидится"
        elif probability <= 30:
            return "Дождя, скорее всего, не будет"
        elif probability <= 50:
            return "Возможен дождь"
        elif probability <= 70:
            return "Скорее всего, будет дождь"
        elif probability <= 90:
            return "Большая вероятность дождя"
        else:
            return "Будет дождь"

        

def get_precipitation_timing(forecast, precipitation_type):
    hourly = forecast["hourly"]

    precipitation_hours = []

    for hour in hourly:
        hour_number = int(hour["time"][11:13])

        # Ночью не учитываем осадки для основного описания дня.
        # Они могут быть добавлены отдельно позже, если понадобится.
        if hour_number < 6:
            continue

        if precipitation_type == "snow":
            is_precipitation = (
                hour["precip_mm"] > 0.1
                or hour["will_it_snow"] == 1
                or hour["chance_of_snow"] >= 30
            )
        else:
            is_precipitation = (
                hour["precip_mm"] > 0.1
                or hour["will_it_rain"] == 1
                or hour["chance_of_rain"] >= 30
            )

        if is_precipitation:
            precipitation_hours.append(hour)

    if not precipitation_hours:
        return ""

    # Группируем часы по периодам
    periods = {
        "morning": [],
        "daytime": [],
        "afternoon": [],
        "evening": [],
    }

    for hour in precipitation_hours:
        hour_number = int(hour["time"][11:13])

        if 6 <= hour_number < 10:
            periods["morning"].append(hour)

        elif 10 <= hour_number < 14:
            periods["daytime"].append(hour)

        elif 14 <= hour_number < 18:
            periods["afternoon"].append(hour)

        elif 18 <= hour_number < 24:
            periods["evening"].append(hour)

    active_periods = [
        name
        for name, hours in periods.items()
        if hours
    ]

    total_hours = len(precipitation_hours)

    # Практически весь день
    if (
        total_hours >= 8
        and len(active_periods) >= 3
    ):
        return f"{get_precipitation_word(precipitation_type)} на весь день"

    # Только один короткий эпизод
    if total_hours <= 2:
        if active_periods == ["morning"]:
            return f"Утром возможен кратковременный {get_precipitation_word(precipitation_type)}"

        if active_periods == ["daytime"]:
            return f"Днём возможен кратковременный {get_precipitation_word(precipitation_type)}"

        if active_periods == ["afternoon"]:
            return f"После обеда возможен кратковременный {get_precipitation_word(precipitation_type)}"

        if active_periods == ["evening"]:
            return f"Вечером возможен кратковременный {get_precipitation_word(precipitation_type)}"

        if active_periods == ["morning", "evening"]:
            return f"{get_precipitation_word(precipitation_type).capitalize()} возможен утром и вечером"

    # Несколько периодов
    if active_periods == ["morning", "evening"]:
        return f"Осадки возможны утром и вечером"

    if active_periods == ["daytime", "evening"]:
        return f"{get_precipitation_word(precipitation_type).capitalize()} ожидается днём и вечером"

    if active_periods == ["afternoon", "evening"]:
        return f"{get_precipitation_word(precipitation_type).capitalize()} ожидается после обеда и вечером"

    if active_periods == ["morning", "daytime", "afternoon", "evening"]:
        return f"{get_precipitation_word(precipitation_type).capitalize()} в течение всего дня"

    # Отдельные периоды
    if active_periods == ["morning"]:
        return f"{get_precipitation_word(precipitation_type).capitalize()} ожидается утром"

    if active_periods == ["daytime"]:
        return f"{get_precipitation_word(precipitation_type).capitalize()} ожидается днём"

    if active_periods == ["afternoon"]:
        return f"{get_precipitation_word(precipitation_type).capitalize()} ожидается после обеда"

    if active_periods == ["evening"]:
        return f"{get_precipitation_word(precipitation_type).capitalize()} ожидается вечером"

    return ""


def get_precipitation_word(precipitation_type):
    if precipitation_type == "snow":
        return "снег"

    return "дождь"

def get_day_scenario(forecast, rain_analysis):
    rain = forecast["chance_of_rain"]
    wind = forecast["max_wind"]
    humidity = forecast["humidity"]
    temp_min = forecast["temp_min"]
    temp_max = forecast["temp_max"]
    condition = forecast["condition"].lower()
    temperature_change = analyze_temperature_change(forecast)

    # 1. Снег
    # При отрицательной температуре значительные осадки
    # считаем снегом независимо от классификации WeatherAPI.
    precipitation_probability = max(
        forecast["chance_of_rain"],
        forecast["chance_of_snow"]
    )

    has_hourly_precipitation = any(
        hour["precip_mm"] > 0.1
        for hour in forecast["hourly"]
    )

    if (
        temp_max < 0
        and (
            precipitation_probability >= 30
            or has_hourly_precipitation
        )
    ):
        return "snowy"

    # 2. Дождь
    if rain >= 70:
        return "rainy"

    if rain >= 30:
        return "small_rain_possible"

    # 3. Очень холодно
    if temp_max < -10:
        return "very_cold"

    # 4. Холодный день
    # Температура имеет приоритет над сильным ветром.
    if temp_max < 5:
        return "cold"

    # 5. Резкое изменение температуры
    if temperature_change == "sharp_cooling":
        return "sharp_cooling"

    if temperature_change == "sharp_warming":
        return "sharp_warming"

    # 6. Сильный ветер
    if wind >= 30:
        return "strong_wind"

    # 7. Туман / высокая влажность
    if humidity >= 90 and (
        "туман" in condition
        or "мгла" in condition
    ):
        return "fog"

    # 9. Очень тепло
    if temp_max >= 30:
        return "unusually_warm"

    # 10. Солнечно и тепло
    if (
        "солнечно" in condition
        or "ясно" in condition
    ) and temp_max >= 18:
        return "sunny_warm"

    # 11. Облачно, но комфортно
    if (
        "облачно" in condition
        or "переменная облачность" in condition
    ) and 10 <= temp_max < 25:
        return "cloudy_comfortable"

    # 12. Обычный спокойный день
    return "ordinary_calm"

def normalize_weather(weather):
    forecast_day = weather["forecast"]["forecastday"][0]

    day = forecast_day["day"]
    astro = forecast_day["astro"]

    hourly = []

    for hour in forecast_day["hour"]:
        hourly.append({
            "time": hour["time"],
            "temp_c": hour["temp_c"],
            "precip_mm": hour["precip_mm"],
            "chance_of_rain": hour["chance_of_rain"],
            "chance_of_snow": hour["chance_of_snow"],
            "will_it_rain": hour["will_it_rain"],
            "will_it_snow": hour["will_it_snow"],
            "condition": hour["condition"]["text"],
            "condition_code": hour["condition"]["code"],
        })

    return {
        "date": forecast_day["date"],
        "temp_min": day["mintemp_c"],
        "temp_max": day["maxtemp_c"],
        "condition": day["condition"]["text"],
        "chance_of_rain": day["daily_chance_of_rain"],
        "chance_of_snow": day["daily_chance_of_snow"],
        "max_wind": day["maxwind_kph"],
        "humidity": day["avghumidity"],
        "total_precip_mm": day["totalprecip_mm"],
        "pressure_mb": weather["current"]["pressure_mb"],
        "sunrise": astro["sunrise"],
        "sunset": astro["sunset"],
        "hourly": hourly,
    }

def normalize_condition(condition):
    condition = condition.lower().strip()

    condition_map = {
        "солнечно": "Ясно",
        "ясно": "Ясно",

        "малооблачно": "Малооблачно",
        "переменная облачность": "Малооблачно",
        "partly cloudy": "Малооблачно",

        "облачно": "Облачно",
        "облачно с прояснениями": "Облачно с прояснениями",

        "пасмурно": "Пасмурно",

        "местами дождь поблизости": "Небольшой дождь",
        "небольшой дождь": "Небольшой дождь",
        "небольшой дождь местами": "Небольшой дождь",

        "умеренный дождь": "Дождь",
        "дождь": "Дождь",

        "сильный дождь": "Сильный дождь",

        "гроза": "Гроза",

        "небольшой снег": "Снег",
        "снег": "Снег",
        "умеренный снег": "Снег",
        "сильный снег": "Сильный снег",

        "туман": "Туман",
        "дымка": "Дымка",
    }

    return condition_map.get(condition, condition)

def get_weather_icon(condition, is_night=False):

    if condition == "Ясно":
        return "🌙" if is_night else "☀️"

    if condition == "Малооблачно":
        return "🌙" if is_night else "🌤️"

    if condition == "Облачно":
        return "☁️"

    if condition == "Облачно с прояснениями":
        return "⛅"

    if condition == "Пасмурно":
        return "☁️"

    if condition == "Небольшой дождь":
        return "🌦"

    if condition == "Дождь":
        return "🌧️"

    if condition == "Сильный дождь":
        return "🌧️"

    if condition == "Гроза":
        return "🌩"

    if condition == "Снег":
        return "❄️"

    if condition == "Сильный снег":
        return "❄️"

    if condition == "Туман":
        return "🌫️"

    if condition == "Дымка":
        return "🌫️"

    return "🌤️"


test_icons = [
    ("Ясно", False),
    ("Ясно", True),
    ("Малооблачно", False),
    ("Малооблачно", True),
    ("Облачно", False),
    ("Небольшой дождь", False),
    ("Дождь", False),
    ("Гроза", False),
    ("Снег", False),
    ("Туман", False),
]


def get_period_weather(forecast):
    periods = {
        "Утром": (6, 9),
        "Днём": (10, 13),
        "Вечером": (18, 21),
        "Ночью": (0, 5),
    }

    result = []

    for period_name, (start_hour, end_hour) in periods.items():
        period_hours = []

        for hour in forecast["hourly"]:
            hour_number = int(hour["time"][11:13])

            if start_hour <= hour_number <= end_hour:
                period_hours.append(hour)

        if not period_hours:
            continue

        middle_hour = period_hours[len(period_hours) // 2]

        temp = middle_hour["temp_c"]

        condition = normalize_condition(
            middle_hour["condition"]
        )

        is_night = period_name == "Вечером" or period_name == "Ночью"

        weather_icon = get_weather_icon(
            condition,
            is_night
        )

        print(
            "DEBUG:",
            period_name,
            condition,
            weather_icon
        )

        result.append(
            f"{period_name} {temp:+.0f}°  {condition} {weather_icon}"
        )

    return "\n".join(result)

def get_precipitation_type(forecast, day_scenario):
    if day_scenario == "snowy":
        return "snow"

    return "rain"


def format_date_ru(date):
    months = {
        1: "января",
        2: "февраля",
        3: "марта",
        4: "апреля",
        5: "мая",
        6: "июня",
        7: "июля",
        8: "августа",
        9: "сентября",
        10: "октября",
        11: "ноября",
        12: "декабря",
    }

    date_obj = datetime.strptime(date, "%Y-%m-%d")

    return f"{date_obj.day} {months[date_obj.month]}"


def pressure_to_mmhg(pressure_mb):
    return round(pressure_mb * 0.750062)


def format_date_ru(date):
    months = {
        1: "января",
        2: "февраля",
        3: "марта",
        4: "апреля",
        5: "мая",
        6: "июня",
        7: "июля",
        8: "августа",
        9: "сентября",
        10: "октября",
        11: "ноября",
        12: "декабря",
    }

    date_obj = datetime.strptime(date, "%Y-%m-%d")

    return f"{date_obj.day} {months[date_obj.month]}"


def pressure_to_mmhg(pressure_mb):
    return round(pressure_mb * 0.750062)


def make_post(forecast):
    date = forecast["date"]
    date_text = format_date_ru(date)
    greeting_icon = random.choice(GREETING_ICONS)

    pressure = pressure_to_mmhg(
        forecast["pressure_mb"]
    )

    precipitation_type = get_precipitation_type(
        forecast,
        day_scenario
    )

    precipitation_probability = (
        forecast["chance_of_snow"]
        if precipitation_type == "snow"
        else forecast["chance_of_rain"]
    )

    precipitation_text = get_precipitation_probability_text(
        precipitation_probability,
        precipitation_type
    )

    precipitation_timing = get_precipitation_timing(
        forecast,
        precipitation_type
    )

    weather_comment = get_editorial_text(
        day_scenario,
        forecast
    )

    temp_min = forecast["temp_min"]
    temp_max = forecast["temp_max"]

    if temp_min < 5:
        clothing = "Утром понадобится тёплая куртка."
    elif temp_min < 12:
        clothing = "Утром лучше захватить лёгкую куртку или ветровку."
    elif temp_max >= 25:
        clothing = "Утром пригодится лёгкая куртка, днём можно переходить на более лёгкую одежду."
    elif temp_max >= 18:
        clothing = "Для утра лучше взять лёгкую куртку или кофту."
    else:
        clothing = "Лучше одеться потеплее."

    post = f"""Доброе утро, Звенигород! {greeting_icon}

Погода на {date_text}

{get_period_weather(forecast)}

💨 Ветер — до {forecast["max_wind"]:.0f} км/ч
💧 Влажность — {forecast["humidity"]:.0f}%
🧭 Давление — {pressure} мм рт. ст.

{weather_comment}


🌅 Восход — {format_time_24(forecast["sunrise"])}
🌇 Закат — {format_time_24(forecast["sunset"])}
"""

    return post









SUNNY_WARM_TEXTS = [
    "Сегодня солнечно и тепло.",
    "Тёплый день с солнечной погодой.",
    "Солнечно, днём будет тепло.",
]

CLOUDY_COMFORTABLE_TEXTS = [
    "Сегодня облачно.",
    "День будет облачным.",
    "Ожидается облачная погода.",
]

RAINY_TEXTS = [
    "Ожидается дождь, зонт будет не лишним.",
    "Сегодня дождливо, пригодится зонт.",
    "Высока вероятность дождя, зонт пригодится.",
]

SMALL_RAIN_POSSIBLE_TEXTS = [
    "Возможен дождь, зонт лучше держать под рукой.",
    "Дождь не исключён, зонт будет не лишним.",
    "Есть вероятность дождя, пригодится зонт.",
]

STRONG_WIND_TEXTS = [
    "Сегодня сильный ветер, пригодится непродуваемая куртка.",
    "Сильный ветер, одежда с защитой от ветра будет кстати.",
    "Ожидается сильный ветер, пригодится непродуваемая одежда.",
]

COLD_TEXTS = [
    "Сегодня холодно, пригодится тёплая куртка.",
    "Холодная погода, лучше одеться теплее.",
    "Холодно, тёплая одежда будет кстати.",
]

FOG_TEXTS = [
    "Влажно и туманно.",
    "Ожидается туман, видимость может быть снижена.",
    "Туманная погода и высокая влажность.",
]

SHARP_COOLING_TEXTS = [
    "Ожидается резкое похолодание, тёплый слой пригодится.",
    "Температура заметно снизится, стоит одеться теплее.",
    "Погода станет холоднее, пригодится тёплая куртка.",
]

SHARP_WARMING_TEXTS = [
    "Температура заметно поднимется.",
    "В течение дня станет заметно теплее.",
    "Ожидается резкое потепление.",
]

UNUSUALLY_WARM_TEXTS = [
    "Сегодня жарко, пригодится лёгкая одежда.",
    "Жаркая погода, лучше выбрать лёгкую одежду.",
    "Ожидается жара.",
]

ORDINARY_CALM_TEXTS = [
    "Температура без резких перепадов.",
    "День без заметных перепадов температуры.",
    "Резкого потепления или похолодания не ожидается.",
]

VERY_COLD_TEXTS = [
    "Очень холодно, пригодится зимняя одежда.",
    "Морозная погода, тёплая одежда обязательна.",
    "Сильный холод, лучше хорошо утеплиться.",
]

SNOWY_TEXTS = [
    "Ожидается снег, пригодятся тёплая куртка и нескользкая обувь.",
    "Снежно и холодно, лучше одеться теплее.",
    "Возможен снег, пригодится зимняя одежда с капюшоном.",
]

def get_weather_photo(scenario):
    return select_weather_photo(
        scenario=scenario,
        photo_scenarios=PHOTO_SCENARIOS,
        photo_dir=PHOTO_DIR,
        manifest="photos/photo_seasons.csv",
    )

def get_editorial_text(scenario, forecast):

    advice = generate_weather_advice(forecast, city=CITY)
    if advice:
        return advice

    # Preserve the wind warning even when rain or cold takes scenario priority.
    if forecast["max_wind"] >= 30:
        if scenario == "snowy" or forecast.get("chance_of_snow", 0) >= 30:
            return "Сильный ветер, возможен снег, пригодится тёплая куртка с капюшоном."
        if scenario in ("rainy", "small_rain_possible") or forecast.get("chance_of_rain", 0) >= 30:
            return "Сильный ветер, возможен дождь, пригодится дождевик с капюшоном."
        return "Сегодня сильный ветер, пригодится непродуваемая куртка."

    if scenario == "sunny_warm":
        texts = SUNNY_WARM_TEXTS

    elif scenario == "cloudy_comfortable":
        texts = CLOUDY_COMFORTABLE_TEXTS

    elif scenario == "rainy":
        texts = RAINY_TEXTS

    elif scenario == "small_rain_possible":
        texts = SMALL_RAIN_POSSIBLE_TEXTS

    elif scenario == "strong_wind":
        texts = STRONG_WIND_TEXTS

    elif scenario == "cold":
        texts = COLD_TEXTS

    elif scenario == "fog":
        texts = FOG_TEXTS

    elif scenario == "sharp_cooling":
        texts = SHARP_COOLING_TEXTS
    elif scenario == "sharp_warming":
        texts = SHARP_WARMING_TEXTS

    elif scenario == "unusually_warm":
        texts = UNUSUALLY_WARM_TEXTS

    elif scenario == "ordinary_calm":
        texts = ORDINARY_CALM_TEXTS

    elif scenario == "very_cold":
        texts = VERY_COLD_TEXTS

    elif scenario == "snowy":
        texts = SNOWY_TEXTS

    else:
        return ""

    text = random.choice(texts)

    return text.format(
        temp_max=forecast["temp_max"]
    )







test_conditions = [
    {
        "name": "Солнечно и тепло",
        "chance_of_rain": 5,
        "chance_of_snow": 0,
        "max_wind": 15,
        "humidity": 40,
        "temp_min": 12,
        "temp_max": 22,
        "condition": "Солнечно",
        "hourly": [],
    },
    {
        "name": "Облачно и комфортно",
        "chance_of_rain": 10,
        "chance_of_snow": 0,
        "max_wind": 15,
        "humidity": 60,
        "temp_min": 10,
        "temp_max": 18,
        "condition": "Облачно",
        "hourly": [],
    },
    {
        "name": "Дождливый день",
        "chance_of_rain": 80,
        "chance_of_snow": 0,
        "max_wind": 15,
        "humidity": 80,
        "temp_min": 10,
        "temp_max": 15,
        "condition": "Дождь",
        "hourly": [],
    },
    {
        "name": "Возможен небольшой дождь",
        "chance_of_rain": 40,
        "chance_of_snow": 0,
        "max_wind": 15,
        "humidity": 70,
        "temp_min": 10,
        "temp_max": 18,
        "condition": "Облачно",
        "hourly": [],
    },
    {
        "name": "Сильный ветер",
        "chance_of_rain": 10,
        "chance_of_snow": 0,
        "max_wind": 35,
        "humidity": 60,
        "temp_min": 10,
        "temp_max": 18,
        "condition": "Облачно",
        "hourly": [],
    },
    {
        "name": "Холодно",
        "chance_of_rain": 10,
        "chance_of_snow": 0,
        "max_wind": 10,
        "humidity": 60,
        "temp_min": 0,
        "temp_max": 3,
        "condition": "Облачно",
        "hourly": [],
    },
    {
        "name": "Туман",
        "chance_of_rain": 10,
        "chance_of_snow": 0,
        "max_wind": 5,
        "humidity": 95,
        "temp_min": 5,
        "temp_max": 12,
        "condition": "Туман",
        "hourly": [],
    },
    {
        "name": "Необычно тепло",
        "chance_of_rain": 10,
        "chance_of_snow": 0,
        "max_wind": 10,
        "humidity": 50,
        "temp_min": 18,
        "temp_max": 31,
        "condition": "Облачно",
        "hourly": [],
    },
    {
    "name": "Резкое похолодание",
    "chance_of_rain": 0,
    "chance_of_snow": 0,
    "max_wind": 10,
    "humidity": 60,
    "temp_min": -6,
    "temp_max": 12,
    "condition": "Облачно",
    "hourly": [
        {"time": "2026-09-09 09:00", "temp_c": 12, "precip_mm": 0},
        {"time": "2026-09-09 12:00", "temp_c": 5, "precip_mm": 0},
        {"time": "2026-09-09 15:00", "temp_c": -4, "precip_mm": 0},
        {"time": "2026-09-09 18:00", "temp_c": -6, "precip_mm": 0},
    ],
    },
    {
    "name": "Резкое потепление",
    "chance_of_rain": 0,
    "chance_of_snow": 0,
    "max_wind": 10,
    "humidity": 60,
    "temp_min": -5,
    "temp_max": 13,
    "condition": "Облачно",
    "hourly": [
        {"time": "2026-09-09 09:00", "temp_c": -5, "precip_mm": 0},
        {"time": "2026-09-09 12:00", "temp_c": 2, "precip_mm": 0},
        {"time": "2026-09-09 15:00", "temp_c": 11, "precip_mm": 0},
        {"time": "2026-09-09 18:00", "temp_c": 13, "precip_mm": 0},
    ],
    },
    {
        "name": "Обычный спокойный день",
        "chance_of_rain": 10,
        "chance_of_snow": 0,
        "max_wind": 15,
        "humidity": 60,
        "temp_min": 8,
        "temp_max": 15,
        "condition": "Пасмурно",
        "hourly": [],
    },
    {
        "name": "Очень холодно",
        "chance_of_rain": 0,
        "chance_of_snow": 0,
        "max_wind": 10,
        "humidity": 60,
        "temp_min": -15,
        "temp_max": -11,
        "condition": "Ясно",
        "hourly": [],
    },
    {
        "name": "Снег при -12 °C",
        "chance_of_rain": 80,
        "chance_of_snow": 0,
        "max_wind": 15,
        "humidity": 80,
        "temp_min": -15,
        "temp_max": -12,
        "condition": "Дождь",
        "hourly": [],
    },
    {
        "name": "Снег при -3 °C",
        "chance_of_rain": 60,
        "chance_of_snow": 0,
        "max_wind": 15,
        "humidity": 80,
        "temp_min": -5,
        "temp_max": -3,
        "condition": "Дождь",
        "hourly": [],
    },
    {
        "name": "Холод + сильный ветер",
        "chance_of_rain": 0,
        "chance_of_snow": 0,
        "max_wind": 35,
        "humidity": 60,
        "temp_min": -1,
        "temp_max": 2,
        "condition": "Облачно",
        "hourly": [],
    },
]



precipitation_tests = [
    {
        "name": "Кратковременный дождь днём",
        "precipitation_type": "rain",
        "hourly": [
            {
                "time": "2026-09-11 12:00",
                "precip_mm": 0.3,
                "chance_of_rain": 60,
                "will_it_rain": 1,
                "chance_of_snow": 0,
                "will_it_snow": 0,
            },
        ],
    },
    {
        "name": "Дождь утром и вечером",
        "precipitation_type": "rain",
        "hourly": [
            {
                "time": "2026-09-11 08:00",
                "precip_mm": 0.3,
                "chance_of_rain": 60,
                "will_it_rain": 1,
                "chance_of_snow": 0,
                "will_it_snow": 0,
            },
            {
                "time": "2026-09-11 20:00",
                "precip_mm": 0.3,
                "chance_of_rain": 60,
                "will_it_rain": 1,
                "chance_of_snow": 0,
                "will_it_snow": 0,
            },
        ],
    },
    {
        "name": "Дождь после обеда и вечером",
        "precipitation_type": "rain",
        "hourly": [
            {
                "time": "2026-09-11 15:00",
                "precip_mm": 0.3,
                "chance_of_rain": 60,
                "will_it_rain": 1,
                "chance_of_snow": 0,
                "will_it_snow": 0,
            },
            {
                "time": "2026-09-11 20:00",
                "precip_mm": 0.3,
                "chance_of_rain": 60,
                "will_it_rain": 1,
                "chance_of_snow": 0,
                "will_it_snow": 0,
            },
        ],
    },
    {
        "name": "Снег утром и вечером",
        "precipitation_type": "snow",
        "hourly": [
            {
                "time": "2026-09-11 08:00",
                "precip_mm": 0.3,
                "chance_of_rain": 0,
                "will_it_rain": 0,
                "chance_of_snow": 70,
                "will_it_snow": 1,
            },
            {
                "time": "2026-09-11 20:00",
                "precip_mm": 0.3,
                "chance_of_rain": 0,
                "will_it_rain": 0,
                "chance_of_snow": 70,
                "will_it_snow": 1,
            },
        ],
    },
]





def send_max_message(text, photo_path=None, *, chat_id):

    if photo_path:
        # 1. Получаем URL для загрузки изображения
        upload_url = "https://platform-api2.max.ru/uploads?type=image"

        upload_request = urllib.request.Request(
            upload_url,
            headers={
                "Authorization": MAX_BOT_TOKEN
            },
            method="POST"
        )

        with urllib.request.urlopen(
            upload_request,
            context=ssl.create_default_context(),
            timeout=30
        ) as response:
            upload_info = json.loads(
                response.read().decode("utf-8")
            )

        # 2. Загружаем изображение
        with open(photo_path, "rb") as photo:
            file_data = photo.read()

        upload_request = urllib.request.Request(
            upload_info["url"],
            data=file_data,
            headers={
                "Authorization": MAX_BOT_TOKEN,
                "Content-Type": "application/octet-stream"
            },
            method="POST"
        )

        with urllib.request.urlopen(
            upload_request,
            context=ssl.create_default_context(),
            timeout=30
        ) as response:
            raw_result = response.read().decode("utf-8")

        result = json.loads(raw_result)

        # 3. Получаем token изображения
        image_token = next(iter(result["photos"].values()))["token"]

        # 4. Формируем сообщение с изображением
        data = json.dumps({
            "text": text,
            "attachments": [
                {
                    "type": "image",
                    "payload": {
                        "token": image_token
                    }
                }
            ]
        }).encode("utf-8")

    else:
        # Сообщение без изображения
        data = json.dumps({
            "text": text
        }).encode("utf-8")

    url = f"https://platform-api2.max.ru/messages?chat_id={chat_id}"

    request = urllib.request.Request(
        url,
        data=data,
        headers={
            "Authorization": MAX_BOT_TOKEN,
            "Content-Type": "application/json"
        },
        method="POST"
    )

    with urllib.request.urlopen(
        request,
        context=ssl.create_default_context(),
        timeout=30
    ) as response:
        return response.read().decode("utf-8")


def publication_error_category(exc):
    # Never log exception text: it can contain tokens, URLs or response bodies.
    if isinstance(exc, InvalidToken):
        return "AUTHENTICATION_ERROR"
    if isinstance(exc, Forbidden):
        return "FORBIDDEN"
    if isinstance(exc, RetryAfter):
        return "RATE_LIMITED"
    if isinstance(exc, BadRequest):
        if "chat not found" in str(exc).lower():
            return "CHAT_NOT_FOUND_OR_INACCESSIBLE"
        return "BAD_REQUEST"
    if isinstance(exc, urllib.error.HTTPError):
        return {
            400: "BAD_REQUEST", 401: "AUTHENTICATION_ERROR",
            403: "FORBIDDEN", 404: "NOT_FOUND", 429: "RATE_LIMITED",
        }.get(exc.code, "HTTP_ERROR")
    if isinstance(exc, (TimedOut, TimeoutError)):
        return "TIMEOUT_DELIVERY_UNKNOWN"
    if isinstance(exc, (NetworkError, urllib.error.URLError)):
        return "NETWORK_ERROR_DELIVERY_UNKNOWN"
    if isinstance(exc, OSError):
        return "IO_ERROR"
    return "UNEXPECTED_ERROR"


_PHOTO_UNSET = object()


async def send_post(text=None, *, selected_photo=_PHOTO_UNSET):
    message = post if text is None else text
    photo_path = get_weather_photo(day_scenario) if selected_photo is _PHOTO_UNSET else selected_photo
    destinations = (
        ("telegram_primary", CHANNEL_ID),
        ("telegram_news", NEWS_CHANNEL_ID),
        ("max_primary", MAX_CHAT_ID),
        ("max_news", MAX_NEWS_CHAT_ID),
    )
    failures = 0
    for destination, chat_id in destinations:
        try:
            if destination.startswith("telegram_"):
                # Include bot initialization and cleanup in this destination's boundary.
                async with Bot(token=TELEGRAM_BOT_TOKEN) as bot:
                    if photo_path:
                        with open(photo_path, "rb") as photo:
                            await bot.send_photo(
                                chat_id=chat_id, photo=photo, caption=message
                            )
                    else:
                        await bot.send_message(chat_id=chat_id, text=message)
            else:
                send_max_message(message, photo_path, chat_id=chat_id)
        except Exception as exc:
            failures += 1
            print(json.dumps({
                "destination": destination, "result": "failure",
                "category": publication_error_category(exc),
            }), flush=True)
        else:
            print(json.dumps({
                "destination": destination, "result": "success", "category": "OK",
            }), flush=True)
    print(json.dumps({
        "publication_result": "failure" if failures else "success",
        "attempted": len(destinations), "failed": failures,
    }), flush=True)
    return failures == 0




def load_credentials():
    global TELEGRAM_BOT_TOKEN, WEATHER_API_KEY, MAX_BOT_TOKEN, MAX_CHAT_ID, MAX_NEWS_CHAT_ID
    TELEGRAM_BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
    WEATHER_API_KEY = os.environ["WEATHER_API_KEY"]
    MAX_BOT_TOKEN = os.environ["MAX_BOT_TOKEN"]
    MAX_CHAT_ID = os.environ["MAX_CHAT_ID"]
    MAX_NEWS_CHAT_ID = os.environ["MAX_NEWS_CHAT_ID"]


def run_v1():
    global weather, forecast, rain_analysis, temperature_level, day_scenario, post
    load_credentials()

    print("\nТЕСТ ИКОНОК:")

    for condition, is_night in test_icons:
        print(
            condition,
            "ночь" if is_night else "день",
            "→",
            get_weather_icon(condition, is_night)
        )

    weather = get_weather()

    forecast = normalize_weather(weather)

    rain_analysis = analyze_rain(forecast)

    temperature_level = get_temperature_level(
        forecast["temp_min"],
        forecast["temp_max"]
    )

    day_scenario = get_day_scenario(
        forecast,
        rain_analysis
    )

    print("\n=== RAIN DIAGNOSTICS ===")

    print("Daily chance of rain:", forecast["chance_of_rain"])

    print("Total precipitation:", forecast["total_precip_mm"])

    print("Rain analysis:", rain_analysis)

    print("Day scenario:", day_scenario)

    for hour in forecast["hourly"]:
        if (
            hour["precip_mm"] > 0
            or hour["chance_of_rain"] > 0
            or "дожд" in hour["condition"].lower()
        ):
            print(
                hour["time"],
                "|",
                hour["condition"],
                "| precip:", hour["precip_mm"],
                "| chance:", hour["chance_of_rain"]
            )

    post = make_post(forecast)

    print("\nПОГОДА ПО ВРЕМЕНИ СУТОК:")

    print(get_period_weather(forecast))

    print("\n" + "=" * 60)

    print("\n" + "=" * 60)

    print("ТЕСТ ВЫБОРА СЦЕНАРИЕВ")

    print("=" * 60)

    print("\n" + "=" * 60)

    print("ТЕСТ ПОЧАСОВЫХ ОСАДКОВ")

    print("=" * 60)

    for test in precipitation_tests:
        timing = get_precipitation_timing(
            {
                "hourly": test["hourly"]
            },
            test["precipitation_type"]
        )

        print(f"\n{test['name']}:")
        print(timing)

    for test in test_conditions:
        scenario = get_day_scenario(test, {})

        print(f"{test['name']}: {scenario}")

    return 0 if asyncio.run(send_post()) else 1


def main(argv=None):
    import argparse
    from pathlib import Path
    from zoneinfo import ZoneInfo

    parser = argparse.ArgumentParser(description="Weather bot / offline V2 preparation")
    parser.add_argument('--logic-version', choices=('v1', 'v2'),
                        default=os.getenv('WEATHER_LOGIC_VERSION', 'v1'))
    parser.add_argument('--v2-input', type=Path)
    parser.add_argument('--publish-date')
    parser.add_argument('--diagnostics-dir', type=Path)
    args = parser.parse_args(argv)
    if args.logic_version not in ('v1', 'v2'):
        print('WEATHER_LOGIC: INVALID_VERSION', flush=True)
        return 2
    if args.logic_version == 'v1':
        if args.v2_input or args.publish_date or args.diagnostics_dir:
            parser.error('V2 options require --logic-version v2')
        return run_v1()

    from weather_v2_integration import (
        PreparationBlocked, live_v2_ready, prepare_v2, save_snapshot,
    )
    from weather_v2_photo import select_v2_photo

    offline = args.v2_input is not None
    if not offline and not live_v2_ready():
        print('WEATHER_V2: LIVE_BLOCKED_OPEN_RULES_OR_UNVERIFIED_CHAIN', flush=True)
        return 2
    if offline and args.publish_date is None:
        parser.error('offline V2 requires --publish-date')
    runtime_diagnostics = None
    try:
        if not offline:
            if args.diagnostics_dir:
                raise PreparationBlocked('PERSISTENT_DIAGNOSTICS_REQUIRES_MANAGED_RETENTION')
            # Default live snapshots never outlive this invocation, including
            # failed preparation/delivery. No artifact upload or log dump.
            import tempfile
            runtime_diagnostics = tempfile.TemporaryDirectory(prefix='weather-v2-diagnostics-')
        # Read-only local preview requires neither credentials nor transport.
        if offline:
            with args.v2_input.open(encoding='utf-8') as stream:
                payload = json.load(stream)
        else:
            load_credentials()
            payload = get_weather(days=2)
        publication_date = args.publish_date or datetime.now(ZoneInfo('Europe/Moscow')).date()
        prepared = prepare_v2(payload, publication_date, greeting_icon=random.choice(GREETING_ICONS))
        diagnostic_directory = args.diagnostics_dir or (runtime_diagnostics.name if runtime_diagnostics else None)
        if diagnostic_directory:
            save_snapshot(prepared, diagnostic_directory)
        if prepared.blockers:
            print(json.dumps({'weather_v2': 'blocked', 'categories': prepared.blockers}))
            return 2
        print(json.dumps({'weather_v2': 'prepared', 'offline': offline,
                          'categories': prepared.diagnostics,
                          'photo_reason': prepared.photo.reason}))
        if offline:
            print(prepared.rendered.text)
            return 0
        # Future authorized activation only. Same isolated sender and no retry.
        photo = select_v2_photo(prepared.photo, PHOTO_SCENARIOS, photo_dir=PHOTO_DIR)
        return 0 if asyncio.run(send_post(prepared.rendered.text, selected_photo=photo)) else 1
    except PreparationBlocked as exc:
        print(json.dumps({'weather_v2': 'blocked', 'category': exc.code}))
        return 2
    except Exception as exc:
        # No raw exception text, request URL, provider body or credentials.
        print(json.dumps({'weather_v2': 'failure', 'category': publication_error_category(exc)}))
        return 2
    finally:
        if runtime_diagnostics is not None:
            runtime_diagnostics.cleanup()


if __name__ in ('__main__', '<run_path>'):
    result = main(None if __name__ == '__main__' else [])
    if result:
        raise SystemExit(result)
