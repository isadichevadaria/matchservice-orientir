"""Воспроизводимый эксперимент чистого алгоритма, без SQL и HTTP."""
import json, random, statistics, time, math
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from app.matching import Profile, Query, match
from app import config
NOW=datetime(2026,12,1,9)
RANKS={'directions':1,'extras':2,'experience':3,'price':4,'availability':5}
Q=Query('psychologist',4000,'online',NOW.date(),NOW.date()+timedelta(days=14),{1,2,3},{11,12},3,RANKS)
def profiles(n):
    r=random.Random(2026)
    return [Profile(i,str(i),'psychologist',r.random()>.1,r.randint(15,55)*100,r.choice(['online','both','offline']),r.randint(0,20),set(r.sample(range(1,7),r.randint(1,6))),set(r.sample(range(11,15),r.randint(1,4))),[NOW+timedelta(days=r.randint(1,18),hours=2)]) for i in range(n)]
def reference(q, ps):
    """Отдельный расчет по формулам для проверки результатов функции match."""
    period_start = max(NOW.date(), q.date_from)
    valid = [
        p for p in ps
        if p.verified
        and p.specialist_type == q.specialist_type
        and p.price <= q.max_price
        and p.session_format in (q.session_format, "both")
        and p.experience_years >= q.min_experience
        and p.free_slots[0] >= NOW
        and period_start <= p.free_slots[0].date() <= q.date_to
    ]
    if not valid: return [],0
    low=min(p.price for p in valid)
    vals=[]
    for p in valid:
        availability_days = (p.free_slots[0].date() - period_start).days
        x = [
            len(q.directions.intersection(p.directions)) / len(q.directions),
            len(q.extras.intersection(p.extras)) / len(q.extras),
            min(1, p.experience_years / config.REFERENCE_EXPERIENCE),
            low / p.price,
            max(0, 1 - availability_days / config.HORIZON_DAYS),
        ]
        score=sum(a*b/15 for a,b in zip(x,[5,4,3,2,1])); vals.append((p.id,score,x[0],p.free_slots[0]))
    return sorted(vals,key=lambda t:(-round(t[1],10),-t[2],t[3]))[:5],len(valid)
def main():
    result=[]; comparisons=0; maxerr=0; quality=[]
    # Проверка результатов: сравниваем состав, порядок кандидатов и итоговые оценки.
    ps=profiles(400)
    shift = timedelta(days=20)
    future_profiles = [replace(p, free_slots=[s + shift for s in p.free_slots]) for p in ps]
    for i in range(100):
        r=random.Random(i); q=Query('psychologist',r.randint(25,50)*100,'online',NOW.date(),NOW.date()+timedelta(days=14),set(r.sample(range(1,7),3)),set(r.sample(range(11,15),2)),3,RANKS)
        selected_profiles = ps
        if i >= 50:
            q = replace(q, date_from=q.date_from + shift, date_to=q.date_to + shift)
            selected_profiles = future_profiles
        got = match(q, selected_profiles, NOW)
        expected, count = reference(q, selected_profiles)
        assert count == got.admissible_count
        assert [c.profile.id for c in got.candidates] == [x[0] for x in expected]
        for c,e in zip(got.candidates,expected): maxerr=max(maxerr,abs(c.total-e[1])); comparisons+=1
        if got.candidates: quality.append(statistics.mean(c.scores['directions'] for c in got.candidates))
    assert maxerr < 1e-10
    # Измерение времени match без генерации профилей, SQL и HTTP; первый вызов - прогрев.
    for n in [100,500,1000,5000,10000]:
        ps=profiles(n); match(Q,ps,NOW); times=[]
        for _ in range(30):
            t=time.perf_counter(); m=match(Q,ps,NOW); times.append((time.perf_counter()-t)*1000)
        result.append({'profiles':n,'admissible':m.admissible_count,'runs':30,'mean_ms':round(statistics.mean(times),3),'p95_ms':round(sorted(times)[math.ceil(.95*len(times))-1],3),'max_ms':round(max(times),3)})
    report = {
        "queries": 100,
        "future_period_queries": 50,
        "comparisons": comparisons,
        "max_abs_error": maxerr,
        "mean_top5_coverage": statistics.mean(quality),
        "load": result,
    }
    Path(__file__).with_name('offline_report.json').write_text(json.dumps(report,indent=2)); print(json.dumps(report,indent=2))
if __name__=='__main__': main()
