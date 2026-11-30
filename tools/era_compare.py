import csv, statistics, datetime
U=datetime.timezone.utc
D={}
for r in csv.reader(open("ha_full.csv")):
    if len(r)<5: continue
    try: t=int(float(r[1]))
    except ValueError: continue
    def f(x):
        try: return float(x)
        except (ValueError,TypeError): return None
    D.setdefault(t,{})[r[0]]=(f(r[2]),f(r[3]),f(r[4]))   # mean,min,max

ERAS=[("9 kW",   datetime.datetime(2023,2,21,tzinfo=U), datetime.datetime(2024,1,26,tzinfo=U)),
      ("4.3 kW", datetime.datetime(2024,1,29,tzinfo=U), datetime.datetime(2024,7,15,tzinfo=U)),
      ("6 kW",   datetime.datetime(2024,7,21,tzinfo=U), datetime.datetime(2025,10,26,tzinfo=U))]
def era_of(t):
    d=datetime.datetime.fromtimestamp(t,U)
    for n,a,b in ERAS:
        if a<=d<b: return n
    return None

rows=[]
for t,v in D.items():
    e=era_of(t)
    if e is None: continue
    fq=v.get("sensor.inv_frequency_1_rps"); od=v.get("sensor.outdoor_air_temp")
    if not fq or not od or fq[0] is None or od[0] is None: continue
    r1=v.get("sensor.outlet_phe_r1t"); r4=v.get("sensor.inlet_temperature_r4t")
    dhw=v.get("sensor.dhw_temperature_r5t"); cop=v.get("sensor.cop")
    fr=v.get("sensor.flow_sensor_l_min")
    rows.append(dict(t=t,era=e,fq_mean=fq[0],fq_min=fq[1],fq_max=fq[2],
        od=od[0], r1=r1[0] if r1 else None, r4=r4[0] if r4 else None,
        dhwt=dhw[0] if dhw else None, cop=cop[0] if cop else None,
        fr=fr[0] if fr else None, frmax=fr[2] if fr else None))
print(f"hours with compressor freq + outdoor temp: {len(rows)}")
for n,_,_ in ERAS:
    print(f"  {n:>7}: {sum(1 for r in rows if r['era']==n):>6} h")

# Running hour = compressor ran at some point. Cycled = stopped within the hour.
# Space heating proxy: flow temp below 44C (DHW pushes above)
print("\n=== Hourly cycling proxy, outdoor-matched (space heating) ===")
print("  'cycled %' = of hours the compressor ran, the share where it also")
print("  stopped at least once (fq_min = 0 while fq_max > 0).")
print(f"\n{'outdoor':>10} {'era':>8} {'run hrs':>8} {'cycled%':>8} {'mean Hz':>8} "
      f"{'dT':>6} {'COP':>6} {'flow max':>9}")
for lo,hi in [(-2,2),(2,5),(5,8),(8,11),(11,15),(15,20)]:
    first=True
    for n,_,_ in ERAS:
        b=[r for r in rows if r["era"]==n and lo<=r["od"]<hi
           and (r["fq_max"] or 0)>0
           and (r["r1"] is None or r["r1"]<44)]
        if len(b)<20: continue
        cyc=sum(1 for r in b if (r["fq_min"] or 0)==0)
        dts=[r["r1"]-r["r4"] for r in b if r["r1"] is not None and r["r4"] is not None]
        cops=[r["cop"] for r in b if r["cop"] and 0.5<r["cop"]<15]
        frs=[r["frmax"] for r in b if r["frmax"] is not None]
        tag=f"{lo} to {hi}" if first else ""; first=False
        print(f"{tag:>10} {n:>8} {len(b):>8} {100*cyc/len(b):>7.1f}% "
              f"{statistics.mean(r['fq_mean'] for r in b):>8.1f} "
              f"{(statistics.median(dts) if dts else float('nan')):>6.2f} "
              f"{(statistics.median(cops) if cops else float('nan')):>6.2f} "
              f"{(statistics.median(frs) if frs else float('nan')):>9.1f}")
    if not first: print()
