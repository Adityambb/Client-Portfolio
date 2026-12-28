"""FlightClub pilot. Single Gunicorn worker. In-memory limits reset on restart."""
from pathlib import Path
import threading, time, json
import fares

live=fares.MODE=='live'
page=(Path(__file__).with_name('hosted.html').read_text('utf8')
      .replace('__FC_MODE__',fares.MODE)
      .replace('__FC_BADGE__','Live fares' if live else 'Demo fares')
      .replace('__FC_TITLE__','Search flights and compare fares against your budget.' if live else 'Compare sample fares and try a price alert for your trip.')).encode()
lock=threading.Lock()
cache={}
requests=[]

def lookup(q):
    if not isinstance(q,dict) or type(q.get('budget'))!=int or any(type(q.get(k))!=bool for k in ('bag','direct')):
        raise ValueError('Invalid search fields.')
    dates=fares.validate(q)
    if live and len(dates)>3:
        raise ValueError('Choose up to three days for live searches during this pilot.')
    rows=[]
    checked=time.time()
    for day in dates:
        key=(q['a'],q['b'],day)
        if not live:
            rows.extend(fares.sample(*key))
            continue
        with lock:
            now=time.time()
            requests[:]=[t for t in requests if now-t<86400]
            if key not in cache or now-cache[key][0]>=3600:
                if len(requests)>=7:
                    raise RuntimeError('Pilot search limit reached. Please try again tomorrow.')
                requests.append(now)
                cache[key]=(now,fares.fetch(*key))
                if len(cache)>32: cache.pop(next(iter(cache)))
            stamp,offers=cache[key]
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
        if path=='/': return send('200 OK',page)
        if path=='/health': return send('200 OK',{'mode':fares.MODE,'ok':True})
    if path!='/api/search' or env['REQUEST_METHOD']!='POST':
        return send('404 Not Found',{'error':'Not found'})
    try:
        length=int(env.get('CONTENT_LENGTH') or 0)
        if not 0<length<=2048 or env.get('CONTENT_TYPE')!='application/json':
            raise ValueError()
        data=lookup(json.loads(env['wsgi.input'].read(length)))
    except RuntimeError as e:
        return send('503 Service Unavailable',{'error':str(e)})
    except (ValueError,TypeError,KeyError,AttributeError,OverflowError):
        return send('400 Bad Request',{'error':'Check airports, budget and travel dates. Use up to three days for live searches or seven for demo.'})
    except Exception:
        return send('502 Bad Gateway',{'error':'Fare search unavailable.'})
    return send('200 OK',data)
