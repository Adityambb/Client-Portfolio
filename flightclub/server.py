"""FlightClub pilot. Single Gunicorn worker. In-memory limits reset on restart."""
from pathlib import Path
import threading, time, json
import fares, datetime as dt, re
from urllib.request import urlopen
from urllib.parse import urlencode

live=fares.MODE=='live'
def render(filename):
    return (Path(__file__).with_name(filename).read_text('utf8')
      .replace('__FC_MODE__',fares.MODE)
      .replace('__FC_BADGE__','Live fares' if live else 'Demo fares')
      .replace('__FC_TITLE__','Search flights and compare fares against your budget.' if live else 'Compare sample fares and try a price alert for your trip.')).encode()
page=render('hosted.html')
preview=render('travel.html')
lock=threading.Lock()
cache={}
requests=[]

def cached(key,fetch):
    with lock:
        now=time.time()
        requests[:]=[t for t in requests if now-t<86400]
        if key not in cache or now-cache[key][0]>=3600:
            if len(requests)>=7:
                raise RuntimeError('Daily pilot limit reached. Try a recent search or check back tomorrow.')
            requests.append(now)
            try:
                value=fetch()
            except RuntimeError:
                raise
            except Exception:
                raise RuntimeError('Flight data is temporarily unavailable. Please try later.') from None
            cache[key]=(time.time(),value)
            if len(cache)>48: cache.pop(next(iter(cache)))
        return cache[key]

def discovery(path,q):
    options=fares.passenger_options(q)
    everywhere=path=='/api/everywhere'
    a=q['a']
    b='' if everywhere else q['b']
    if not re.fullmatch('[A-Z]{3}',a) or (not everywhere and (not re.fullmatch('[A-Z]{3}',b) or a==b)):
        raise ValueError()
    start,end=map(dt.date.fromisoformat,[q['start'],q['end']])
    if not fares.today()<=start<=end<=fares.today()+dt.timedelta(days=360) or (end-start).days>30:
        raise ValueError()
    if not live: raise RuntimeError('Live discovery requires a configured provider.')
    def fetch():
        params=dict(api_key=fares.KEY,departure_id=a,gl='in',hl='en',currency='INR',type=2,**options)
        if everywhere:
            params.update(engine='google_flights_deals',outbound_date=str(start) if start==end else f'{start},{end}')
        else:
            params.update(engine='google_flights_calendar',arrival_id=b,date_range_start=str(start),date_range_end=str(end))
        with urlopen('https://serpapi.com/search.json?'+urlencode(params),timeout=23) as res:
            data=json.load(res)
        if data.get('error') or data.get('search_metadata',{}).get('status')!='Success':
            raise RuntimeError('No prices available for this request. Try another month or search a single date.')
        if data.get('search_parameters',{}).get('currency')!='INR':
            raise RuntimeError('Could not verify the currency for these prices.')
        picks={}
        for x in data.get('deals' if everywhere else 'prices',[]) or []:
            day=x.get('outbound_date') or ''
            price=x.get('price')
            dest=x.get('arrival_airport_code','') if everywhere else b
            if not (type(price)==int and price>0 and str(start)<=day<=str(end) and dest and dest!=a and re.fullmatch('[A-Z]{3}',dest)): continue
            if x.get('departure_airport_code',a)!=a or x.get('return_date'): continue
            key=dest if everywhere else day
            if key not in picks or price<picks[key]['price']:
                picks[key]=dict(b=dest,date=day,price=price,name=x.get('name') or dest,country=x.get('country') or '',stops=x.get('stops'))
        return sorted(picks.values(),key=lambda x:x['price'])
    t,items=cached((path,a,b,start,end,tuple(options.values())),fetch)
    return dict(checked=t,items=items)

def lookup(q):
    if not isinstance(q,dict) or type(q.get('budget'))!=int or any(type(q.get(k))!=bool for k in ('bag','direct')):
        raise ValueError('Invalid search fields.')
    options=fares.passenger_options(q)
    if not live and options!=fares.passenger_options({}):
        raise RuntimeError('Group and cabin fares require a live provider.')
    dates=fares.validate(q)
    if live and len(dates)>3:
        raise ValueError('Choose up to three days for live searches during this pilot.')
    rows=[]
    checked=float("inf") if live else time.time()
    for day in dates:
        key=(q['a'],q['b'],day)
        if not live:
            rows.extend(fares.sample(*key))
            continue
        stamp,offers=cached((*key,tuple(options.values())),lambda: fares.fetch(*key,**options))
        checked=min(checked,stamp)
        rows.extend(offers)
    return dict(mode=fares.MODE,checked=checked,flights=fares.compare(rows,q),
                unknown=sum(f['bag'] is None for f in rows))

def application(env,start):
    def send(status,data):
        html=isinstance(data,bytes)
        payload=data if html else json.dumps(data).encode()
        start(status,[('Content-Type','text/html; charset=utf-8' if html else 'application/json'),
            ('Content-Length',str(len(payload))),('Cache-Control','no-store'),
            ('X-Content-Type-Options','nosniff'),('X-Frame-Options','DENY'),
            ('Referrer-Policy','no-referrer'),('Content-Security-Policy',"default-src 'none'; connect-src 'self' https://cadkytslbdnaydqykzhv.supabase.co; script-src 'unsafe-inline' https://cdn.jsdelivr.net/npm/@supabase/supabase-js@2.49.8/dist/umd/supabase.js; style-src 'unsafe-inline'; img-src data:; base-uri 'none'; frame-ancestors 'none'")])
        return [] if env['REQUEST_METHOD']=='HEAD' else [payload]
    path=env['PATH_INFO']
    if env['REQUEST_METHOD'] in ('GET','HEAD'):
        if path=='/preview-travellers': return send('200 OK',preview)
        if path=='/': return send('200 OK',page)
        if path=='/health': return send('200 OK',{'mode':fares.MODE,'ok':True})
    if path not in ('/api/search','/api/everywhere','/api/calendar') or env['REQUEST_METHOD']!='POST':
        return send('404 Not Found',{'error':'Not found'})
    try:
        length=int(env.get('CONTENT_LENGTH') or 0)
        if not 0<length<=2048 or env.get('CONTENT_TYPE')!='application/json':
            raise ValueError()
        q=json.loads(env['wsgi.input'].read(length))
        data=lookup(q) if path=='/api/search' else discovery(path,q)
    except RuntimeError as e:
        return send('503 Service Unavailable',{'error':str(e)})
    except (ValueError,TypeError,KeyError,AttributeError,OverflowError):
        return send('400 Bad Request',{'error':'Check passengers, cabin, airports and dates. Use up to three days for exact searches.'})
    except Exception:
        return send('502 Bad Gateway',{'error':'Fare search unavailable.'})
    return send('200 OK',data)
