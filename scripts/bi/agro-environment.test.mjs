import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import {
  flattenSoilWater,
  flattenFlood,
  riskRain,
  sameSceneTime,
  collectAgroEnvironment,
} from './agro-environment.mjs';

assert(sameSceneTime('2026-10-25T04:04:24.250Z', '2026-10-25T04:04:24.25Z'));
assert(!sameSceneTime('2026-10-25T04:04:24.250Z', '2026-10-25T04:04:25.25Z'));
assert(!sameSceneTime(null, '2026-10-25T04:04:24.25Z'));

const districts = [{ district_code: '7301', district: 'เมืองนครปฐม' }];
const weather = [
  {
    timezone: 'Asia/Bangkok',
    latitude: 13.8,
    longitude: 100.1,
    hourly_units: { soil_moisture_9_to_27cm: 'm³/m³' },
    daily_units: { et0_fao_evapotranspiration: 'mm' },
    daily: {
      time: ['2026-10-20'],
      et0_fao_evapotranspiration: [null],
      precipitation_sum: [1],
    },
    hourly: {
      time: Array.from(
        { length: 24 },
        (_, i) => '2026-10-20T' + String(i).padStart(2, '0') + ':00'
      ),
      soil_moisture_9_to_27cm: Array(24).fill(0.3),
    },
  },
];
const row = flattenSoilWater(weather, districts, '2026-10-20')[0];
assert(Math.abs(row.soil_moisture_m3m3 - 0.3) < 1e-12);
assert.equal(row.et0_mm, null);
weather[0].hourly.soil_moisture_9_to_27cm[0] = null;
assert.equal(
  flattenSoilWater(weather, districts, '2026-10-20')[0].soil_moisture_m3m3,
  null
);
assert.equal(
  flattenFlood(
    { items: [], numberReturned: 0, numberMatched: 0 },
    districts,
    '7days',
    'now'
  )[0].flood_rai,
  null
);
assert.throws(() =>
  flattenFlood(
    { items: [], numberReturned: 0, numberMatched: 2 },
    districts,
    '7days',
    'now'
  )
);
const flood = flattenFlood(
  {
    items: [
      {
        provinceCode: 73,
        amphoeCode: 7301,
        tambonCode: 730101,
        flood: 3200,
        rice: 1600,
      },
    ],
    numberReturned: 1,
    numberMatched: 1,
  },
  districts,
  '7days',
  'now'
)[0];
assert.equal(flood.flood_rai, 2);
assert.equal(flood.source_date, null);
assert.match(flood.source_status, /ไม่ระบุวันภาพ/);
const districtsGeo = {
  features: Array.from({ length: 7 }, (_, i) => ({
    properties: { amp_code: String(7301 + i), amp_th: `district ${i}` },
    geometry: {
      coordinates: [
        [
          [100, 13],
          [100.1, 13.1],
        ],
      ],
    },
  })),
};
const partial = await collectAgroEnvironment({
  districtsGeo,
  now: new Date('2026-10-20T05:00:00Z'),
  fetcher: async (url) =>
    String(url).includes('api.open-meteo.com')
      ? { ok: true, json: async () => Array(7).fill(weather[0]) }
      : { ok: false, status: 503 },
});
const areas = districtsGeo.features.map(({ properties: p }) => ({
  district_code: p.amp_code,
  district: p.amp_th,
}));
const stamp = '2026-12-20T08:00:00Z';
const stations = {
  meta: { updatedAt: stamp },
  data: areas.map(({ district_code }) => ({
    province: 'นครปฐม',
    amphoeCode: district_code,
    rainAccumulation7dMm: 0,
    rainAccumulationSource: 'model',
    rainObservedAt: '2026-12-20T15:00',
  })),
};
const live = {
  metadata: { fetchedAt: stamp, status: 'partial' },
  forecast: areas.flatMap(({ district_code }) =>
    Array.from({ length: 7 }, (_, i) => ({
      amphoeCode: district_code,
      variable: 'ForecastRain',
      interval: 'P-Daily',
      unit: 'mm',
      value: i,
      source: 'test',
      observedAt: `2026-12-${20 + i}T07:00:00+07:00`,
    }))
  ),
};
const risk = () => riskRain(live, stations, areas, new Date(stamp));
assert.equal(risk()[0].PastRainMm, 0);
assert.equal(risk()[6].ForecastRainMm, 21);
assert.throws(() => riskRain(live, stations, areas, new Date('2026-12-23')));
const shift = (ms) => new Date(Date.parse(stamp) + ms).toISOString();
const hour = 3600000;
stations.meta.updatedAt = shift(-47 * hour);
stations.data[0].rainObservedAt = shift(-94 * hour);
assert.throws(risk, /rain observation 7301/);
stations.meta.updatedAt = stamp;
for (const ms of [-48 * hour, 23 * hour, 60001]) {
  stations.data[0].rainObservedAt = shift(ms);
  assert.throws(risk, /rain observation 7301/);
}
for (const ms of [-48 * hour + 1, 60000]) {
  stations.data[0].rainObservedAt = shift(ms);
  assert.equal(risk().length, 7);
}
stations.data[0].rainObservedAt = stamp;
live.forecast[0].value = null;
assert.throws(risk);
live.forecast[0].value = 0;
live.forecast[1].observedAt = live.forecast[0].observedAt;
assert.throws(risk);
assert.equal(partial.public_soil_water.count, 7);
assert.equal(partial.public_ndvi_classes, undefined);
assert.equal(partial.public_flood_monitor, undefined);
execFileSync(
  process.env.PYTHON || 'python',
  [fileURLToPath(new URL('./ndvi-image-stats.py', import.meta.url)), '--check'],
  { stdio: 'inherit' }
);
console.log(
  'Weather units/completeness, missing values, flood pagination/date and NDVI checks passed.'
);
