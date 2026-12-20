"""Deterministic, offline rendering of resolved Editorial Contract 1.1 data."""

from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
import math
import re

from weather_logic import Forecast, Period, Precipitation, resolve_is_day
from weather_conditions import PRECIPITATION_LABELS as PHASE_NAMES
from weather_conditions import condition_for

LIMIT = 1024
COMMENT_LIMIT = 180
LABELS = {'morning': 'Утро', 'day': 'День', 'evening': 'Вечер', 'night': 'Ночь'}
ADVERBS = {'morning': 'Утром', 'day': 'Днём', 'evening': 'Вечером', 'night': 'Ночью'}
MONTHS = ('января', 'февраля', 'марта', 'апреля', 'мая', 'июня',
          'июля', 'августа', 'сентября', 'октября', 'ноября', 'декабря')
ICING_KINDS = ('freezing_rain', 'freezing_drizzle')
WARNING_NAMES = {
    'thunder': 'гроза', 'blizzard': 'метель', 'blowing_snow': 'перенос снега ветром',
    'freezing_fog': 'замерзающий туман', 'ice_pellets': 'ледяная крупа',
    'dust_storm': 'пыльная буря', 'sandstorm': 'песчаная буря',
    'heavy_snow': 'сильный снег', 'heavy_rain': 'сильный дождь',
}
FEMININE = {'thunder', 'blizzard', 'ice_pellets', 'dust_storm', 'sandstorm'}
CATEGORY_NAMES = {
    'clear': 'ясно', 'partly_cloudy': 'переменная облачность', 'cloudy': 'облачно',
    'overcast': 'пасмурно', 'mist': 'дымка', 'fog': 'туман', 'haze': 'мгла',
    'dust_haze': 'пыльная мгла', 'blowing_dust': 'перенос пыли ветром',
    'smoke': 'дым', 'smoky_haze': 'дымная мгла', 'smog': 'смог',
    'saharan_dust': 'сахарская пыль', 'dust': 'пыль',
}



class RenderingBlocked(ValueError):
    def __init__(self, code, blockers=()):
        self.code = code
        self.blockers = tuple(blockers)
        super().__init__(code)


@dataclass(frozen=True)
class Ancillary:
    humidity: float | None = None
    pressure_mb: float | None = None
    sunrise: str | None = None  # validated HH:MM
    sunset: str | None = None


@dataclass(frozen=True)
class RenderedForecast:
    period_lines: tuple[str, ...]
    comment: str
    text: str
    mandatory_warnings: tuple[tuple[str, str], ...]  # period, kind
    compact: bool


def utf16_length(text):
    return len(text.encode('utf-16-le')) // 2


def rounded(value):
    return int(Decimal(str(value)).to_integral_value(rounding=ROUND_HALF_UP))


def _signed(value):
    return f'{value:+d}' if value else '0'


def _temperature(period):
    value = period.temperature
    if value.mode == 'range':
        return f'{_signed(value.rounded_minimum)}…{_signed(value.rounded_maximum)}°'
    if value.mode == 'representative':
        return f'{_signed(value.representative)}°'
    return ''


def _resolved(forecast):
    blockers = set(forecast.unresolved_rules)
    for period in forecast.periods:
        blockers.update(period.unresolved_rules)
        for item in period.precipitation:
            blockers.update(item.unresolved_rules)
            if item.unresolved_hours:
                blockers.add('UNRESOLVED_PRECIPITATION')
        for item in period.hours:
            blockers.update(item.unresolved_rules)
            if item.likelihood == 'unresolved':
                blockers.add('UNRESOLVED_HOUR')
        if any(hazard.likelihood == 'unresolved' for hazard in period.hazards):
            blockers.add('UNRESOLVED_HAZARD')
    if blockers:
        raise RenderingBlocked('UNRESOLVED_RULES', sorted(blockers))


def _warnings(period):
    kinds = {item.kind for item in period.hazards}
    recognized = (*ICING_KINDS, *WARNING_NAMES)
    if not kinds <= set(recognized):
        raise RenderingBlocked('UNKNOWN_HAZARD')
    return tuple(kind for kind in recognized if kind in kinds)


def _possible(kind):
    if kind == 'unknown':
        return 'возможны '
    return 'возможна ' if kind in FEMININE else 'возможен '


def _phase_name(kind):
    return 'снег с дождём' if kind == 'sleet' else PHASE_NAMES[kind][0]


def _precipitation_phrase(item: Precipitation, period: Period):
    if item.kind not in PHASE_NAMES:
        raise RenderingBlocked('UNSUPPORTED_PRECIPITATION_KIND')
    if item.kind in ICING_KINDS:
        return 'осадки' if item.expected_hours else 'возможны осадки'
    generic = _phase_name(item.kind)
    if not item.expected_hours:
        return _possible(item.kind) + generic
    if item.kind == 'sleet':
        return generic

    _, light, heavy, _ = PHASE_NAMES[item.kind]
    expected = [episode for episode in item.episodes if episode.likelihood == 'expected']
    intensities = {intensity for episode in expected for intensity, _ in episode.intensity_counts}
    heavy_kind = {'snow': 'heavy_snow', 'rain': 'heavy_rain'}.get(item.kind)
    strong_hours = sum(hazard.kind == heavy_kind and hazard.likelihood == 'expected'
                       for hazard in period.hazards)
    if heavy_kind and strong_hours == item.expected_hours and item.duration == 'prolonged':
        return heavy
    if (intensities == {'light'}
            and sum(count for episode in expected for _, count in episode.intensity_counts) == item.expected_hours):
        return light
    return generic


def _sky(period):
    if period.condition_count < 4:
        return ''
    if period.predominant in CATEGORY_NAMES:
        return CATEGORY_NAMES[period.predominant]
    categories = [category for category, _ in period.category_counts if category in CATEGORY_NAMES]
    cloud_categories = {'clear', 'partly_cloudy', 'cloudy', 'overcast'}
    if len(categories) > 1 and set(categories) <= cloud_categories:
        if set(categories) == {'cloudy', 'overcast'}:
            return 'преимущественно облачно'
        return 'переменная облачность'
    if categories:
        main = max((pair for pair in period.category_counts if pair[0] in CATEGORY_NAMES),
                   key=lambda pair: pair[1])[0]
        return CATEGORY_NAMES[main]
    return ''


def render_period(period: Period) -> str | None:
    if period.unresolved_rules or any(item.unresolved_rules for item in period.hours):
        raise RenderingBlocked('UNRESOLVED_RULES', period.unresolved_rules)
    warnings = _warnings(period)
    if period.time_count < 4:
        return None

    label = LABELS[period.name]
    events = sorted(period.precipitation, key=lambda item: item.episodes[0].start)
    expected = [item for item in events if item.expected_hours]
    expected = [item for item in expected if item.kind not in ICING_KINDS] or expected
    possible = [item for item in events if not item.expected_hours and item.kind not in warnings]
    sky = _sky(period)
    if not expected and not possible and not sky:
        possible = [item for item in events if not item.expected_hours]
    # Describe the known phase without repeating a generic possibility.
    if any(item.kind != 'unknown' for item in possible):
        possible = [item for item in possible if item.kind != 'unknown']
    pieces = ([] if expected or not sky else [sky])
    pieces.extend(_precipitation_phrase(item, period) for item in expected + possible)
    if not pieces:
        warning = next((kind for kind in warnings if kind in WARNING_NAMES), None)
        if warning is None:
            return None
        pieces.append(_possible(warning) + WARNING_NAMES[warning])

    if warnings:
        icon = '⚠️'
        if warnings == ('heavy_snow',) and any(
                hazard.likelihood == 'expected' for hazard in period.hazards):
            icon = '❄️'
    elif expected or possible:
        event = (expected or possible)[0]
        matching = [item.condition for item in period.hours
                    if item.condition.precipitation == event.kind
                    and (not event.expected_hours or item.likelihood == 'expected')]
        icons = {item.emoji(period.is_day) for item in matching}
        icon = next(iter(icons)) if len(icons) == 1 else PHASE_NAMES[event.kind][3]
        if period.condition_count == 0:
            icon = '❔'
    elif period.predominant:
        candidates = [item.condition for item in period.hours if item.condition.category == period.predominant]
        icon = candidates[0].emoji(period.is_day) if candidates else None
    elif sky == 'переменная облачность':
        icon = condition_for(1003).emoji(resolve_is_day(item.hour for item in period.hours))
    else:
        icon = next((item.condition.emoji(period.is_day) for item in period.hours
                     if CATEGORY_NAMES.get(item.condition.category) == sky), '❔')
        if sky == 'преимущественно облачно':
            icon = condition_for(1006).emoji(period.is_day)

    temperature = _temperature(period)
    separator = f'{temperature} · ' if temperature else ''
    body = ', '.join(dict.fromkeys(pieces))
    return f'{label}: {separator}{body}' + (f' {icon}' if icon else '')


def clothing_advice(period):
    """Contract §6: factors coincide in source hours; no inferred feels-like.

    Returns wording with an explicit clock qualifier for a one-hour episode.
    Umbrella advice is handled by the rain comment, not a temperature threshold.
    """
    candidates = []
    for item in period.hours:
        hour = item.hour
        freezing = ((hour.temp_c is not None and hour.temp_c <= 0)
                    or (hour.feelslike_c is not None and hour.feelslike_c <= 0))
        cool = (hour.temp_c is not None and hour.feelslike_c is not None
                and hour.temp_c <= 8 and hour.feelslike_c <= 5)
        cold = freezing or cool
        wind = (hour.wind_kph or 0) >= 20
        gust = (hour.gust_kph or 0) >= 30
        strong_gust = (hour.gust_kph or 0) >= 40
        wet = item.precipitation in ('rain', 'freezing_rain', 'freezing_drizzle') and item.likelihood in ('expected', 'possible')
        choices = (
            (cold and wet and (wind or gust), 0, 'пригодится тёплая непромокаемая одежда с капюшоном'),
            (cold and (wind or strong_gust), 1, 'пригодится тёплая непродуваемая одежда'),
            (wet and (wind or gust), 2, 'пригодится защита от дождя с капюшоном'),
            (freezing, 3, 'пригодится тёплая одежда'),
            (cool, 4, 'пригодится тёплый дополнительный слой'),
        )
        candidates.extend((key, hour.time, text) for allowed, key, text in choices if allowed)
    # Prefer a supported general recommendation over a more severe isolated hour.
    for key in range(5):
        matching = sorted((time, text) for rank, time, text in candidates if rank == key)
        for first, second in zip(matching, matching[1:]):
            if (second[0] - first[0]).total_seconds() == 3600:
                return first[1]
    if candidates:
        _, time, text = min(candidates)
        return 'в ' + time.strftime('%H:%M') + ' ' + text
    return None


def _with_advice(base, period, *, umbrella=False):
    advice = clothing_advice(period)
    if advice is None and umbrella:
        advice = 'зонт может пригодиться'
    result = base + ', ' + advice if advice else base
    return result if utf16_length(result) <= COMMENT_LIMIT else base


def _wind_comment(period):
    rain = any(item.precipitation == 'rain' and item.likelihood == 'expected' for item in period.hours)
    base = 'Сильный ветер' if period.wind.speed_level == 'high' else 'Сильные порывы'
    if rain:
        base += ' и дождь'
    if period.felt_colder_episodes:
        return _with_advice(base + ', по ощущениям холоднее', period)
    return _with_advice(base, period)


def _event_comment(period, event, likelihood):
    kind = event.kind
    prefix = ADVERBS[period.name]
    if kind == 'rain' and likelihood == 'expected' and event.duration == 'brief':
        phrase = prefix + ' пройдёт дождь'
    else:
        phrase = prefix + (' ожидается ' if likelihood == 'expected' else ' ' + _possible(kind)) + _phase_name(kind)
    return _with_advice(phrase, period, umbrella=kind == 'rain')


def _join_with_and(parts):
    if len(parts) < 2:
        return ''.join(parts)
    return ', '.join(parts[:-1]) + ' и ' + parts[-1]


def _periods_phrase(names):
    return _join_with_and([ADVERBS[name].lower() for name in names]).capitalize()


def _hazard_comments(periods):
    # Group warnings only when their periods and forecast confidence agree.
    groups = {}
    icing = []
    for kind in ('icing', *WARNING_NAMES):
        source_kinds = ICING_KINDS if kind == 'icing' else (kind,)
        affected = {'expected': [], 'possible': []}
        for period in periods:
            likelihoods = {h.likelihood for h in period.hazards if h.kind in source_kinds}
            if likelihoods:
                # The ice-pellet hazard is a code-only candidate, but the
                # precipitation assessment separately confirms its occurrence.
                confirmed_ice = kind == 'ice_pellets' and any(
                    event.kind == kind and event.expected_hours for event in period.precipitation)
                likelihood = 'expected' if 'expected' in likelihoods or confirmed_ice else 'possible'
                affected[likelihood].append(period.name)
        for likelihood, names in affected.items():
            if names:
                if kind == 'icing':
                    consequence = 'возможно обледенение' if likelihood == 'expected' else 'возможна гололедица'
                    icing.append(f'{_periods_phrase(names)} {consequence}.')
                else:
                    groups.setdefault((tuple(names), likelihood), []).append(kind)

    comments = icing
    for (names, likelihood), kinds in groups.items():
        if likelihood == 'expected':
            verb = 'ожидается ' if len(kinds) == 1 else 'ожидаются '
        else:
            verb = _possible(kinds[0]) if len(kinds) == 1 else 'возможны '
        comments.append(f'{_periods_phrase(names)} {verb}{_join_with_and([WARNING_NAMES[kind] for kind in kinds])}.')
    return comments


def _comment(forecast: Forecast):
    _resolved(forecast)
    periods = forecast.periods
    warnings = _hazard_comments(periods)
    if warnings:
        if any(h.kind in ICING_KINDS for h in forecast.hazards):
            warnings.append('Будьте осторожны на дорогах и тротуарах.')
        wind = [period.name for period in periods if period.wind.speed_level == 'high']
        gusts = [period.name for period in periods if period.wind.gust_level == 'high']
        if wind and wind == gusts:
            warnings.append(f'{_periods_phrase(wind)} сильный ветер с порывами.')
        else:
            if wind:
                warnings.append(f'{_periods_phrase(wind)} сильный ветер.')
            if gusts:
                warnings.append(f'{_periods_phrase(gusts)} сильные порывы.')
        return ' '.join(warnings)

    # Contract §8: prolonged precipitation precedes unrelated wind; concurrent
    # rain and wind are combined (the exact scenario 14 wording).
    for period in periods:
        for event in period.precipitation:
            if event.expected_hours and event.duration == 'prolonged':
                if event.kind == 'rain' and (period.wind.speed_level == 'high' or period.wind.gust_level == 'high'):
                    return _wind_comment(period)
                return _event_comment(period, event, 'expected')
    for period in periods:
        if period.wind.speed_level == 'high' or period.wind.gust_level == 'high':
            return _wind_comment(period)
    for period in periods:
        if period.felt_colder_episodes:
            return _with_advice('По ощущениям холоднее', period)
    for likelihood in ('expected', 'possible'):
        for period in periods:
            if period.time_count < 4:
                continue
            for kind in ('snow', 'rain', 'sleet', 'ice_pellets', 'unknown'):
                event = next((item for item in period.precipitation if item.kind == kind
                              and (item.expected_hours if likelihood == 'expected' else item.possible_hours)), None)
                if event is not None:
                    return _event_comment(period, event, likelihood)
    for period in periods:
        if period.wind.speed_level == 'candidate':
            return _with_advice(ADVERBS[period.name] + ' заметный ветер', period)
        if period.wind.gust_level == 'candidate':
            return _with_advice(ADVERBS[period.name] + ' порывистый ветер', period)
    daytime = [item for period in periods[:3] for item in period.hours]
    temperatures = [item.hour.temp_c for item in daytime if item.hour.temp_c is not None]
    if len(temperatures) == 18 and max(temperatures) < 0:
        return _with_advice('Морозно', periods[0])
    # Existing V1 warm threshold (18), retained for ordinary warm/clear wording.
    if len(daytime) == 18 and all(item.condition.category == 'clear' for item in daytime):
        day = periods[1].temperature
        warm = day.minimum is not None and day.minimum >= 18
        return 'Днём ясно и тепло' if warm else 'Днём ясно'
    for period in periods:
        advice = clothing_advice(period)
        if advice:
            return advice.capitalize()
    if all(period.condition_coverage == 'complete' and period.predominant in ('cloudy', 'overcast')
           for period in periods[:3]):
        return 'День будет облачным'
    if any(period.condition_coverage != 'complete' for period in periods):
        return ''
    return 'Без заметных погодных явлений'


def deterministic_comment(forecast: Forecast):
    comment = _comment(forecast)
    if comment and not comment.endswith(('.', '!', '?', '…')):
        return comment + '.'
    return comment


def _finite(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False


def _clock(value):
    if type(value) is str and re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d', value):
        return value
    return None


def _weather_details(forecast, *, compact=False):
    hours = [item.hour for period in forecast.periods for item in period.hours]
    speeds = [item.wind_kph for item in hours if item.wind_kph is not None]
    gusts = [item.gust_kph for item in hours if item.gust_kph is not None]
    lines = []
    if speeds:
        lines.append(f'💨 {"Сильный ветер" if max(speeds) >= 30 else "Ветер"} — до {rounded(max(speeds))} км/ч')
    if gusts:
        lines.append(f'💨 {"Сильные порывы" if max(gusts) >= 40 else "Порывы"} — до {rounded(max(gusts))} км/ч')
    felt = [item.feelslike.minimum for item in forecast.periods
            if item.felt_colder_episodes and item.feelslike.minimum is not None]
    if felt and not compact:
        lines.append(f'По ощущениям — до {_signed(rounded(min(felt)))}°')
    return lines


def render_forecast(forecast: Forecast, ancillary: Ancillary | None = None,
                    *, greeting_icon='🌼') -> RenderedForecast:
    _resolved(forecast)
    ancillary = ancillary or Ancillary()
    date = forecast.publish_date
    heading = f'Доброе утро, Звенигород! {greeting_icon}\n\nПогода на {date.day} {MONTHS[date.month-1]}'
    lines = tuple(line for period in forecast.periods if (line := render_period(period)) is not None)
    comment = deterministic_comment(forecast)
    mandatory = tuple((period.name, kind) for period in forecast.periods for kind in _warnings(period))
    if not mandatory and utf16_length(comment) > COMMENT_LIMIT:
        raise RenderingBlocked('COMMENT_TOO_LONG')

    def weather_details(*, compact=False):
        details = _weather_details(forecast, compact=compact)
        if _finite(ancillary.humidity) and 0 <= ancillary.humidity <= 100:
            details.append(f'💧 Влажность — {rounded(ancillary.humidity)}%')
        if not compact and _finite(ancillary.pressure_mb):
            details.append(f'🧭 Давление — {rounded(ancillary.pressure_mb * .750062)} мм рт. ст.')
        return details

    astronomy = []
    if _clock(ancillary.sunrise):
        astronomy.append('🌅 Восход — ' + ancillary.sunrise)
    if _clock(ancillary.sunset):
        astronomy.append('🌇 Закат — ' + ancillary.sunset)

    def compose(selected_lines, selected_details, selected_comment, footer=()):
        blocks = [heading, '\n'.join(selected_lines), '\n'.join(selected_details), selected_comment, '\n'.join(footer)]
        return '\n\n'.join(block for block in blocks if block)

    if any(warning not in comment for warning in _hazard_comments(forecast.periods)):
        raise RenderingBlocked('WARNING_LOST')
    text = compose(lines, weather_details(), comment, astronomy)
    compact = utf16_length(text) > LIMIT
    if compact:
        text = compose(lines, weather_details(compact=True), comment, astronomy)
    if utf16_length(text) > LIMIT:
        raise RenderingBlocked('MESSAGE_TOO_LONG')
    return RenderedForecast(lines, comment, text, mandatory, compact)
