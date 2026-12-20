"""Reviewed synthetic outputs, independent of provider text and network."""
from dataclasses import replace
from datetime import datetime, timedelta
import json
import unittest
from unittest.mock import patch

from test_weather_logic import FIXTURES, load_fixture, raw_hour, raw_period
from weather_logic import Hazard, analyze_hours
from weather_rendering import (Ancillary, RenderingBlocked, deterministic_comment,
                               render_forecast, render_period, utf16_length)


class RenderingTests(unittest.TestCase):
    def test_eighteen_exact_outputs(self):
        expected = json.loads((FIXTURES / 'rendering' / 'expected_v22.json').read_text())
        self.assertEqual(len(expected), 18)
        for path, target in zip(sorted(FIXTURES.glob('*.json')), expected, strict=True):
            with self.subTest(path=path.name):
                data, hours = load_fixture(path)
                forecast = analyze_hours(hours, data['publish_date'])
                result = render_forecast(forecast)
                self.assertEqual(list(result.period_lines), target['lines'])
                self.assertEqual(result.comment, target['comment'])
                self.assertEqual(result.text, target['text'])
                self.assertNotRegex(
                    result.text,
                    r'возможный (снег|дождь)|снег разной интенсивности|смешанные осадки|дождь со снегом'
                    r'|ненадолго пойдёт|кратковременно|в другие часы|продолжительный (снег|дождь)'
                    r'|(снег|дождь), временами сильный|ледяной дождь|замерзающая морось'
                    r'|прогноз (неполный|предварительный)|неполные данные|данных (мало|недостаточно)'
                    r'|нет прогноза|погодные условия не уточнены|\[| / |;')
                if result.comment:
                    self.assertRegex(result.comment, r'[^.!?…][.!?…]$')
                for line in result.period_lines:
                    self.assertNotRegex(line, r'\d{2}:\d{2}')
                self.assertLessEqual(utf16_length(result.text), 1024)
                self.assertEqual(result, render_forecast(forecast))

    def test_utf16_and_compaction_preserve_four_lines_and_warnings(self):
        self.assertEqual(utf16_length('🌤️'), 3)
        data, hours = load_fixture(sorted(FIXTURES.glob('07_*.json'))[0])
        forecast = analyze_hours(hours, data['publish_date'])
        # Controlled ancillary content pressure forces the optional-info branch.
        with patch('weather_rendering._weather_details', side_effect=lambda f, compact=False: [] if compact else ['x'*1000]):
            result = render_forecast(forecast, Ancillary(humidity=70, sunrise='07:00'))
        self.assertTrue(result.compact)
        self.assertEqual(len(result.period_lines), 4)
        self.assertIn('⚠️', result.period_lines[2])
        self.assertIn('Вечером возможно обледенение.', result.comment)
        self.assertIn('Будьте осторожны на дорогах и тротуарах.', result.comment)
        self.assertIn('Влажность — 70%', result.text)
        self.assertIn('Восход — 07:00', result.text)
        self.assertLessEqual(utf16_length(result.text), 1024)

    def test_budget_fails_closed_instead_of_cutting_warnings(self):
        forecast = analyze_hours(raw_period(), '2026-11-04')
        with patch('weather_rendering.render_period', return_value='x'*300):
            with self.assertRaisesRegex(RenderingBlocked, 'MESSAGE_TOO_LONG'):
                render_forecast(forecast)

    def test_unresolved_decisions_cannot_be_rendered(self):
        forecast = analyze_hours(raw_period(code=1087), '2026-11-04')
        period = replace(forecast.periods[0], unresolved_rules=('FUTURE_UNAPPROVED_RULE',))
        forecast = replace(forecast, periods=(period, *forecast.periods[1:]),
                           unresolved_rules=('FUTURE_UNAPPROVED_RULE',))
        self.assertTrue(forecast.unresolved_rules)
        with self.assertRaisesRegex(RenderingBlocked, 'UNRESOLVED_RULES'):
            render_forecast(forecast)
        with self.assertRaises(RenderingBlocked):
            render_period(forecast.periods[0])

    def test_missing_temperature_and_daylight_are_not_invented(self):
        hours = raw_period(code=1000, temp=None, is_day=None)
        result = render_forecast(analyze_hours(hours, '2026-11-04'))
        self.assertEqual(result.period_lines, ('Утро: ясно',))

    def test_partial_warning_not_suppressed_or_promoted(self):
        hours = [raw_hour(code=1198, chance_of_rain=0)]
        forecast = analyze_hours(hours, '2026-11-04')
        result = render_forecast(forecast)
        self.assertFalse(result.period_lines)
        self.assertIn('Утром возможна гололедица.', result.comment)
        self.assertIn(('morning', 'freezing_rain'), result.mandatory_warnings)

    def test_hazards_precede_wind_and_wind_is_still_visible(self):
        data, hours = load_fixture(sorted(FIXTURES.glob('07_*.json'))[0])
        for hour in hours:
            hour.update(wind_kph=35, gust_kph=50)
        result = render_forecast(analyze_hours(hours, data['publish_date']))
        self.assertIn('Вечером возможно обледенение.', result.comment)
        self.assertIn('Сильный ветер', result.text)
        self.assertIn('Сильные порывы', result.text)

    def test_precipitation_intensity_peak_does_not_describe_the_whole_period(self):
        for ordinary, heavy, phase, probability, snow in (
                (1213, 1225, 'снег', 'chance_of_snow', 1),
                (1183, 1195, 'дождь', 'chance_of_rain', 0)):
            with self.subTest(phase=phase):
                hours = raw_period(code=ordinary, snow_cm=snow, precip_mm=.8, **{probability: 90})
                hours[2]['condition']['code'] = heavy
                result = render_forecast(analyze_hours(hours, '2026-11-04'))
                self.assertRegex(result.period_lines[0], rf' · {phase} [^ ]+$')
                self.assertIn(f'Утром ожидается сильный {phase}.', result.comment)
                self.assertNotIn('08:00', result.period_lines[0])
                for hour in hours:
                    hour['condition']['code'] = heavy
                result = render_forecast(analyze_hours(hours, '2026-11-04'))
                self.assertIn(f' · сильный {phase}', result.period_lines[0])

    def test_possible_heavy_snow_does_not_set_the_intensity_of_expected_snow(self):
        hours = raw_period(code=1225, temp=-2, chance_of_snow=55, snow_cm=1, precip_mm=.8)
        hours[2].update(condition={'code': 1213}, chance_of_snow=90)
        result = render_forecast(analyze_hours(hours, '2026-11-04'))
        self.assertIn('· небольшой снег', result.period_lines[0])
        self.assertNotIn('временами сильный', result.period_lines[0])
        self.assertIn('Утром возможен сильный снег', result.comment)

    def test_separate_rain_and_snow_are_not_sleet(self):
        hours = raw_period(code=1009, temp=0)
        hours[0].update(condition={'code': 1183}, chance_of_rain=90, precip_mm=.2)
        hours[4].update(condition={'code': 1213}, chance_of_snow=90, precip_mm=.2)
        line = render_forecast(analyze_hours(hours, '2026-11-04')).period_lines[0]
        self.assertIn('небольшой дождь', line)
        self.assertIn('небольшой снег', line)
        self.assertNotIn('снег с дождём', line)
        self.assertNotIn('пасмурно', line)
        hours[4]['condition']['code'] = 1204
        line = render_forecast(analyze_hours(hours, '2026-11-04')).period_lines[0]
        self.assertIn('снег с дождём', line)
        self.assertNotIn('возможен снег с дождём', line)
        hours[4]['condition']['code'] = 1069
        line = render_forecast(analyze_hours(hours, '2026-11-04')).period_lines[0]
        self.assertIn('возможен снег с дождём', line)

    def test_possible_rain_uses_one_sky_description(self):
        hours = raw_period(code=1009, chance_of_rain=55)
        for hour in hours[3:]:
            hour['condition']['code'] = 1006
        line = render_forecast(analyze_hours(hours, '2026-11-04')).period_lines[0]
        self.assertIn('преимущественно облачно, возможен дождь', line)
        self.assertEqual(line.count('возможен дождь'), 1)

    def test_hazard_comment_groups_periods_and_keeps_other_hazards(self):
        hours = raw_period()
        hours += [raw_hour(f'2026-11-04 {h:02}:00') for h in range(12, 24)]
        for index in (0, 12):
            hours[index]['condition']['code'] = 1198
        hours[6]['condition']['code'] = 1087
        hours[-1].update(condition={'code': 1198}, chance_of_rain=85, precip_mm=.2)
        result = render_forecast(analyze_hours(hours, '2026-11-04'))
        self.assertIn('Утром возможна гололедица.', result.comment)
        self.assertIn('Вечером возможно обледенение.', result.comment)
        self.assertIn('Днём возможна гроза.', result.comment)
        self.assertIn(' · осадки ⚠️', result.period_lines[2])
        for line in result.period_lines[:3]:
            self.assertIn('⚠️', line)
        hours[-1]['condition']['code'] = 1006
        hours[12].update(condition={'code': 1072}, gust_kph=45)
        result = render_forecast(analyze_hours(hours, '2026-11-04'))
        self.assertIn('Утром и вечером возможна гололедица.', result.comment)
        self.assertIn('Днём возможна гроза.', result.comment)
        self.assertIn('Вечером сильные порывы.', result.comment)
        self.assertNotRegex(result.text, r'ледяной дождь|замерзающая морось')

    def test_absent_details_are_omitted_and_zero_values_are_rendered(self):
        forecast = analyze_hours(raw_period(temp=0, wind_kph=0, gust_kph=None), '2026-11-04')
        result = render_forecast(forecast, Ancillary(humidity=0, sunrise='00:00'))
        self.assertIn('Утро: 0°', result.text)
        self.assertIn('Ветер — до 0 км/ч', result.text)
        self.assertIn('Влажность — 0%', result.text)
        self.assertIn('Восход — 00:00', result.text)
        self.assertNotRegex(result.text, r'Закат|Порывы')

        forecast = analyze_hours(raw_period(wind_kph=None, gust_kph=0), '2026-11-04')
        result = render_forecast(forecast, Ancillary(sunset='00:00'))
        self.assertIn('Порывы — до 0 км/ч', result.text)
        self.assertIn('Закат — 00:00', result.text)
        self.assertNotRegex(result.text, r'Ветер|Влажность|Восход')

    def test_ancillary_cannot_inject_provider_strings(self):
        forecast = analyze_hours(raw_period(), '2026-11-04')
        result = render_forecast(forecast, Ancillary('SECRET', 'SECRET', 'SECRET', 'SECRET'))
        self.assertNotIn('SECRET', result.text)

    def test_temperature_jump_does_not_change_text_values(self):
        data, hours = load_fixture(sorted(FIXTURES.glob('18_*.json'))[0])
        forecast = analyze_hours(hours, data['publish_date'])
        self.assertIn('TEMP_JUMP', [d.code for d in forecast.diagnostics])
        self.assertIn('+10…+17°', render_forecast(forecast).period_lines[1])

    def test_wind_twenty_does_not_trigger_clothing_advice(self):
        data, hours = load_fixture(sorted(FIXTURES.glob('09_*.json'))[0])
        comment = deterministic_comment(analyze_hours(hours, data['publish_date']))
        self.assertEqual(comment, 'Утром заметный ветер.')
        self.assertNotIn('куртк', comment)

    def test_unknown_hazard_blocks_and_warning_loss_blocks(self):
        forecast = analyze_hours(raw_period(), '2026-11-04')
        period = replace(forecast.periods[0], hazards=(Hazard('UNSUPPORTED', forecast.periods[0].start, 'possible'),))
        with self.assertRaisesRegex(RenderingBlocked, 'UNKNOWN_HAZARD'):
            render_forecast(replace(forecast, periods=(period, *forecast.periods[1:])))
        data, hours = load_fixture(sorted(FIXTURES.glob('07_*.json'))[0])
        with patch('weather_rendering.deterministic_comment', return_value='missing warning'):
            with self.assertRaisesRegex(RenderingBlocked, 'WARNING_LOST'):
                render_forecast(analyze_hours(hours, data['publish_date']))


class TelegramCaptionTests(unittest.TestCase):
    def setUp(self):
        # A cold front: icing before warmer rain, then refreezing and snow
        # behind the front. Each hour has one WeatherAPI condition code.
        conditions = (
            # Code, temperature, rain probability, snow probability, mm, cm.
            (1147, -2, 0, 0, 0, 0),
            (1168, -1, 55, 0, .1, 0),
            (1198, 0, 55, 0, .2, 0),
            (1183, 1, 80, 0, .4, 0),
            (1183, 2, 80, 0, .8, 0),
            (1189, 3, 85, 0, 1, 0),
            (1189, 4, 85, 0, 2, 0),
            (1195, 5, 90, 0, 8, 0),
            (1195, 6, 90, 0, 9, 0),
            (1273, 5, 85, 0, 1, 0),
            (1189, 4, 85, 0, 2, 0),
            (1183, 3, 80, 0, .8, 0),
            (1183, 2, 80, 0, .4, 0),
            (1198, 0, 85, 0, .3, 0),
            (1201, -1, 90, 0, .8, 0),
            (1204, -1, 75, 75, .7, .3),
            (1237, -1, 80, 0, .6, 0),
            (1213, -2, 0, 85, .3, .5),
            (1225, -2, 0, 95, 1.1, 1.5),
            (1225, -3, 0, 95, 1.1, 1.6),
            (1117, -4, 0, 90, .8, 1.2),
            (1117, -4, 0, 90, .6, 1),
            (1114, -5, 0, 0, 0, 0),
            (1114, -5, 0, 0, 0, 0),
        )
        start = datetime(2026, 11, 4, 6)
        self.hours = []
        for index, (code, temp, rain, snow, mm, cm) in enumerate(conditions):
            wind, gust, felt_drop = ((12, 21, 2), (25, 46, 4),
                                    (26, 48, 5), (37, 59, 7))[index // 6]
            self.hours.append(raw_hour(
                (start + timedelta(hours=index)).strftime('%Y-%m-%d %H:%M'),
                code=code, temp=temp, feelslike_c=temp - felt_drop,
                chance_of_rain=rain, chance_of_snow=snow, precip_mm=mm,
                snow_cm=cm, wind_kph=wind, gust_kph=gust, is_day=int(2 <= index < 10),
            ))
        self.date = '2026-11-04'
        self.ancillary = Ancillary(humidity=95, sunrise='07:40', sunset='16:54')

    def test_frontal_passage_preserves_hazards_in_four_periods_within_telegram_limit(self):
        result = render_forecast(analyze_hours(self.hours, self.date), self.ancillary)
        length = len(result.text.encode('utf-16-le')) // 2
        self.assertEqual(utf16_length(result.text), length)
        self.assertLessEqual(length, 1024)
        self.assertEqual(len(result.period_lines), 4)
        self.assertEqual(set(result.mandatory_warnings), {
            ('morning', 'freezing_fog'), ('morning', 'freezing_drizzle'),
            ('morning', 'freezing_rain'), ('day', 'thunder'), ('day', 'heavy_rain'),
            ('evening', 'freezing_rain'), ('evening', 'ice_pellets'),
            ('night', 'heavy_snow'), ('night', 'blizzard'), ('night', 'blowing_snow'),
        })
        for warning in (
                'Утром возможна гололедица.', 'Утром возможен замерзающий туман.',
                'Днём возможна гроза.', 'Днём ожидается сильный дождь.',
                'Вечером возможно обледенение.', 'Вечером ожидается ледяная крупа.',
                'Ночью ожидается сильный снег.', 'Ночью возможны метель и перенос снега ветром.',
                'Днём, вечером и ночью сильные порывы.'):
            self.assertIn(warning, result.comment)
        self.assertIn('💨 Сильные порывы — до 59 км/ч', result.text)

    def test_missing_night_hours_drop_line_but_keep_night_warnings(self):
        # Keep one forecast hour for each of the three night hazards.
        hours = self.hours[:18] + self.hours[18::2]
        result = render_forecast(analyze_hours(hours, self.date), self.ancillary)
        self.assertEqual(len(result.period_lines), 3)
        self.assertNotIn('Ночь:', result.text)
        self.assertIn('Ночью ожидается сильный снег.', result.comment)
        self.assertIn('Ночью возможны метель и перенос снега ветром.', result.comment)
        self.assertLessEqual(len(result.text.encode('utf-16-le')) // 2, 1024)

    def test_compaction_fits_exact_utf16_budget_and_blocks_one_unit_below(self):
        forecast = analyze_hours(self.hours, self.date)
        full = render_forecast(forecast, self.ancillary)
        optional = '\nПо ощущениям — до -12°'
        self.assertIn(optional, full.text)
        required_text = full.text.replace(optional, '', 1)
        required_units = len(required_text.encode('utf-16-le')) // 2
        # Tighten only the budget to exercise the boundary using real weather text.
        with patch('weather_rendering.LIMIT', required_units):
            compact = render_forecast(forecast, self.ancillary)
        self.assertTrue(compact.compact)
        self.assertEqual(compact.text, required_text)
        self.assertEqual(len(compact.text.encode('utf-16-le')) // 2, required_units)
        self.assertEqual(compact.mandatory_warnings, full.mandatory_warnings)
        self.assertEqual(compact.comment, full.comment)
        with patch('weather_rendering.LIMIT', required_units - 1):
            with self.assertRaises(RenderingBlocked) as blocked:
                render_forecast(forecast, self.ancillary)
        self.assertEqual(blocked.exception.code, 'MESSAGE_TOO_LONG')
