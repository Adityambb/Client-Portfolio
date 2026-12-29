"""Provider adapters. Prices are whole INR for one adult."""
import json, os, re, hashlib, datetime as dt
from urllib.parse import urlencode
from urllib.request import urlopen

KEY = os.getenv('SERPAPI_KEY','').strip()
MODE = 'live' if KEY else 'demo'

def today():
    return dt.datetime.now(dt.timezone(dt.timedelta(hours=5,minutes=30))).date()

def validate(q):
    a,b=q['a'],q['b']
    if not re.fullmatch('[A-Z]{3}',a) or not re.fullmatch('[A-Z]{3}',b) or a==b:
        raise ValueError('Choose two different three-letter airports.')
    start,end=map(dt.date.fromisoformat,[q['start'],q['end']])
    if start<today() or not 0<=(end-start).days<=6 or end>today()+dt.timedelta(days=360):
        raise ValueError('Choose 1–7 consecutive dates within the next 360 days.')
    if not 0<=int(q['budget'])<=10000000:
        raise ValueError('Check your budget.')
    return [(start+dt.timedelta(days=i)).isoformat() for i in range((end-start).days+1)]

def sample(a,b,date):
    seed=int(hashlib.sha256((a+b+date).encode()).hexdigest()[:6],16)
    base={'PAT':3650,'GOI':4290,'JAI':3690,'SXR':5990,'BOM':3980,'DEL':3890}.get(b,3100+seed%2300)
    base+=int(date[-2:])%4*100
    minutes={'PAT':75,'GOI':165,'JAI':140,'SXR':195,'BOM':170,'DEL':140}.get(b,125)
    for i,(name,add,bag,stop) in enumerate([('IndiGo',0,900,0),('Air India',640,0,0),('Akasa Air',-490,0,1),('IndiGo',990,0,0),('Air India Express',200,650,0)]):
        dep=dt.datetime.fromisoformat(date)+dt.timedelta(minutes=365+i*191+seed%25)
        dur=minutes+i*5+stop*135
        yield dict(date=date,airline=name,dep=str(dep)[:16],arr=str(dep+dt.timedelta(minutes=dur))[:16],
                   duration=dur,stops=stop,price=base+add,bag=bag,number=['6E','AI','QP','6E','IX'][i]+' '+str(101+seed%700+i))

def parse(data,a,b,date):
    if data.get('error') or data.get('search_metadata',{}).get('status')!='Success':
        raise RuntimeError('Provider could not complete the search. Check your key and quota.')
    seen=set()
    for x in data.get('best_flights',[])+data.get('other_flights',[]):
        legs=x.get('flights',[])
        if not legs or not isinstance(x.get('price'),int) or x['price']<=0: continue
        first,last=legs[0]['departure_airport'],legs[-1]['arrival_airport']
        if first['id']!=a or last['id']!=b or not first['time'].startswith(date): continue
        number=' / '.join(l.get('flight_number','') for l in legs)
        key=(number,first['time'],x['price'])
        if key in seen: continue
        seen.add(key)
        included=any(re.fullmatch(r'(?:1 |one )?checked (?:bag|baggage) included',v,re.I) for v in x.get('extensions',[]))
        yield dict(date=date,airline=legs[0]['airline'],dep=first['time'],arr=last['time'],
                   duration=x['total_duration'],stops=len(legs)-1,number=number,price=x['price'],bag=0 if included else None)

def passenger_options(q):
    keys=('adults','children','infants_in_seat','infants_on_lap','travel_class')
    opts={k:q.get(k,d) for k,d in zip(keys,(1,0,0,0,1))}
    if any(type(n)!=int or n<0 for n in opts.values()):
        raise ValueError('Invalid traveller counts or cabin.')
    if (opts['adults']<1 or sum(opts[k] for k in keys[:4])>9
            or opts['infants_on_lap']>opts['adults']
            or not 1<=opts['travel_class']<=4):
        raise ValueError('Check group size, lap infants and cabin.')
    return opts

def fetch(a,b,date,**options):
    if not KEY: return list(sample(a,b,date))
    query=urlencode(dict(engine='google_flights',api_key=KEY,departure_id=a,arrival_id=b,
                         outbound_date=date,type=2,currency='INR',gl='in',hl='en',**passenger_options(options)))
    from urllib.error import HTTPError, URLError
    try:
        with urlopen('https://serpapi.com/search.json?'+query,timeout=23) as r:
            data=json.load(r)
    except HTTPError as exc:
        message={401:'Key rejected. Copy the current key from your SerpApi dashboard.',
                 403:'Access denied. Verify account access in SerpApi.',
                 429:'Search limit reached. Check your free balance and try later.',
                 400:'Provider rejected the search. Check the airport codes and dates.'}
        raise RuntimeError(message.get(exc.code,'Provider unavailable. Try again later.')) from None
    except (URLError,TimeoutError):
        raise RuntimeError('Cannot connect to SerpApi. Check your internet connection and retry.') from None
    return list(parse(data,a,b,date))

def compare(rows,q):
    matches=[]
    for f in rows:
        if q['direct'] and f['stops']: continue
        if q['bag'] and f['bag'] is None: continue
        total=f['price']+(f['bag'] if q['bag'] else 0)
        if not int(q['budget']) or total<=int(q['budget']):
            matches.append(dict(f,total=total))
    return sorted(matches,key=lambda f:f['total'])


