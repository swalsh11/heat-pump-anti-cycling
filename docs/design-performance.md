# Design performance curve (Daikin EBLA06E3V3, 6 kW)

← back to [README](../README.md)

The manufacturer's ecodesign data for the 6 kW Altherma 3 R monobloc is stored in
[`data/ebla06e3v3_ecodesign.json`](data/ebla06e3v3_ecodesign.json) (EU 811/2013 and 813/2013 data sheet, EN 14825, average climate).
It is the yardstick for "is this unit delivering what it should?".

| Outdoor | W35 capacity | W35 COP | W55 capacity | W55 COP |
|---|---|---|---|---|
| -10 °C (TOL) | 6.00 kW | 2.49 | 5.36 kW | 1.53 |
| -7 °C | 6.00 kW | 2.86 | 5.90 kW | 1.98 |
| +2 °C | 3.90 kW | 4.25 | 3.90 kW | 3.16 |
| +7 °C | 3.20 kW | 6.30 | 3.00 kW | 4.49 |
| +12 °C | 3.30 kW | 7.78 | 3.30 kW | 6.10 |

Rated A7/W35: 6.00 kW at 1.24 kW electrical (COP 4.85). SCOP 4.52 at 35 °C, 3.28 at 55 °C. Tbiv -6 °C, TOL -10 °C, Cdh 1.00.

**How to read it.** The +2, +7 and +12 °C capacities are declared at the part-load points with no cycling degradation (Cdh 1.00).
They are best read as what the unit delivers at **low modulation**, about 3.2-3.9 kW, not as the building load. That makes them the
turndown floor: below roughly 3.2-3.3 kW of demand the compressor cannot modulate any further and the unit has to cycle. The -7 °C,
bivalent and TOL points are full-capacity points.

## Measured against it (one house, 1 Oct - 5 Dec 2026, space heating, compressor running)

Design values interpolated at the measured outdoor and mean flow temperature in each bin
(tool: [heat-pump-cycling `design_compare.py`](https://github.com/swalsh11/heat-pump-cycling)).

| Outdoor | Heat kW (measured / design) | Electricity kW (measured / design) | COP (measured / design) | Measured as % of design COP |
|---|---|---|---|---|
| 0-2 °C | 5.42 / 4.10 | 1.41 / 1.06 | 3.83 / 3.87 | 99% |
| 2-4 °C | 5.18 / 3.79 | 1.25 / 0.86 | 4.15 / 4.42 | 94% |
| 4-6 °C | 4.41 / 3.50 | 0.93 / 0.66 | 4.72 / 5.28 | 89% |
| 6-8 °C | 3.65 / 3.21 | 0.71 / 0.51 | 5.17 / 6.28 | 82% |
| 8-10 °C | 3.86 / 3.23 | 0.72 / 0.48 | 5.37 / 6.80 | 79% |
| 10-12 °C | 4.07 / 3.27 | 0.74 / 0.44 | 5.51 / 7.40 | 74% |
| 12-14 °C | 4.01 / 3.30 | 0.70 / 0.42 | 5.69 / 7.78 | 73% |

- **Cold weather matches the design curve** (94-99% of design COP below 4 °C), where runs are long and the unit modulates up.
- **Mild weather falls well short** (73-82% of design COP above 6 °C). The unit runs at about 3.7-4.1 kW, 15-25% above the design
  low-modulation figure, drawing 40-70% more electricity than the design point.
- The drop in efficiency lines up with the onset of short cycling in the same house: runs are long below about 6 °C and a few
  minutes long above 9 °C. A lot of each short run is start-up and ramp, which is the least efficient part of a compressor cycle.
- Caveats: the heat is flow rate x delta-T from a separate heat meter (a flow-sensor error scales it directly), the electrical feed includes
  pumps and standby as well as the compressor, and the lab figures exclude defrost and field losses. Treat the shape and the trend as the
  result, not the absolute percentages.

## Using it

- Expected output and COP at any outdoor / flow temperature: interpolate the table above (linear in outdoor temperature, linear in
  leaving-water temperature between W35 and W55).
- Turndown margin: demand below the part-load capacity (about 3.2-3.3 kW at 7-12 °C) means the unit will cycle.
- To measure your own installation against the curve, run `design_compare.py` from
  [heat-pump-cycling](https://github.com/swalsh11/heat-pump-cycling).

## Loading your own unit's data

The guardian's turndown-margin sensor attributes (`turndown_margin_kw`, `expected_min_duty`, `turndown_outdoor_c`) compare the house's expected demand with the compressor's minimum output. By default that minimum is the `min_output_kw` option (1.8 kW), which is a guess. With ecodesign data the floor comes from the unit's declared part-load capacity at the current outdoor temperature (about 3.2-3.9 kW for the EBLA06E3V3). This is observation only: it does not change any decision or write.

1. Find your unit's EN 14825 / EU 811/2013 data sheet (installer PDF, EPREL, product register): Pdh (kW) and COPd at Tj = -7, +2, +7, +12 C for 35 C flow and, ideally, 55 C flow (Average climate).
2. Copy `docs/data/ebla06e3v3_ecodesign.json`, replace the numbers (keep the `points` -> `W35`/`W55` -> `"<outdoor C>"` -> `pdh_kw`, `cop` shape). W55 may be omitted: it is then estimated as 0.65 x the W35 COP.
3. Either paste the JSON into **Configure > Design data** or save it as `<HA config>/anti_short_cycle/ecodesign.json` and reload the integration.
4. Check the sensor attributes: `min_output_source` should read `design data`, and `min_output_used_kw` shows the floor in use.

Validation: at least 4 outdoor temperatures, spanning one at or below 0 C and one at or above 7 C; `pdh_kw` 0.3-60; `cop` 1-12. An invalid pasted entry is rejected in the form with the reason; an invalid file is ignored (logged) and `min_output_kw` stays in use.

