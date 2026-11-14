from datetime import datetime, timezone
from pathlib import Path
from typing import Literal
import os, re, secrets, sqlite3
from fastapi import FastAPI, HTTPException, Depends, Header
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

BASE = Path(__file__).resolve().parent
DB = str(BASE / 'skincare_data.db')
API_KEY = os.environ.get('SKINCARE_API_KEY')
app = FastAPI(title='Skincare Dock')

def connect():
    conn = sqlite3.connect(DB, timeout=10)
    conn.row_factory = sqlite3.Row
    return conn

def now():
    return datetime.now(timezone.utc).isoformat()

def authorize(key: str = '', x_api_key: str = Header(default='')):
    supplied = x_api_key or key
    if not API_KEY or not secrets.compare_digest(supplied, API_KEY):
        raise HTTPException(401, 'Incorrect API key, or SKINCARE_API_KEY is not set on server')

def normalize(uid):
    compact = uid.replace(':', '').replace(' ', '').replace('-', '').upper()
    if not re.fullmatch(r'(?:[0-9A-F]{2}){4,10}', compact):
        raise HTTPException(422, 'Invalid tag UID')
    return ':'.join(compact[i:i+2] for i in range(0, len(compact), 2))

with connect() as c:
    c.executescript('''
    CREATE TABLE IF NOT EXISTS readings (
      id INTEGER PRIMARY KEY AUTOINCREMENT, timestamp TEXT NOT NULL,
      device_id TEXT NOT NULL, temperature REAL NOT NULL, humidity REAL NOT NULL);
    CREATE TABLE IF NOT EXISTS products (
      uid TEXT PRIMARY KEY, name TEXT NOT NULL, brand TEXT NOT NULL,
      category TEXT NOT NULL, routine TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS scans (
      id INTEGER PRIMARY KEY AUTOINCREMENT, event_id TEXT UNIQUE NOT NULL,
      timestamp TEXT NOT NULL, device_id TEXT NOT NULL, uid TEXT NOT NULL,
      mode TEXT NOT NULL, product_name TEXT);
    CREATE TABLE IF NOT EXISTS settings (id INTEGER PRIMARY KEY CHECK(id=1), mode TEXT NOT NULL);
    INSERT OR IGNORE INTO settings VALUES (1, 'assign');
    ''')

class Reading(BaseModel):
    device_id: str = Field(min_length=1, max_length=100)
    temperature: float = Field(ge=-45, le=130)
    humidity: float = Field(ge=0, le=100)

class Scan(BaseModel):
    uid: str
    device_id: str = Field(min_length=1, max_length=100)
    event_id: str = Field(min_length=1, max_length=120)

class Product(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    brand: str = Field(default='', max_length=120)
    category: str = Field(default='Other', max_length=60)
    routine: Literal['AM', 'PM', 'Both'] = 'Both'

class Mode(BaseModel):
    mode: Literal['assign', 'use']

@app.get('/')
def home():
    return FileResponse(BASE / 'static' / 'index.html', headers={'Cache-Control':'no-store'})

@app.post('/readings', dependencies=[Depends(authorize)])
def add_reading(r: Reading):
    timestamp = now()
    with connect() as c:
        c.execute('INSERT INTO readings(timestamp,device_id,temperature,humidity) VALUES (?,?,?,?)',
                  (timestamp,r.device_id,r.temperature,r.humidity))
    return {'saved':True, 'timestamp':timestamp}

@app.post('/api/scans', dependencies=[Depends(authorize)])
def add_scan(s: Scan):
    uid = normalize(s.uid)
    with connect() as c:
        c.execute('BEGIN IMMEDIATE')
        previous = c.execute('SELECT * FROM scans WHERE event_id=?',(s.event_id,)).fetchone()
        if previous:
            return {'saved':True, 'duplicate':True, 'scan':dict(previous)}
        mode = c.execute('SELECT mode FROM settings WHERE id=1').fetchone()[0]
        product = c.execute('SELECT * FROM products WHERE uid=?',(uid,)).fetchone()
        timestamp = now()
        cur = c.execute('INSERT INTO scans(event_id,timestamp,device_id,uid,mode,product_name) VALUES (?,?,?,?,?,?)',
                        (s.event_id,timestamp,s.device_id,uid,mode,product['name'] if product else None))
    return {'saved':True, 'id':cur.lastrowid, 'mode':mode, 'product':dict(product) if product else None}

@app.put('/api/tags/{uid}', dependencies=[Depends(authorize)])
def assign(uid: str, p: Product):
    uid = normalize(uid)
    if not p.name.strip():
        raise HTTPException(422, 'Product name is required')
    with connect() as c:
        c.execute('INSERT INTO products VALUES (?,?,?,?,?) ON CONFLICT(uid) DO UPDATE SET name=excluded.name,brand=excluded.brand,category=excluded.category,routine=excluded.routine',
                  (uid,p.name.strip(),p.brand.strip(),p.category,p.routine))
    return {'saved':True}

@app.put('/api/mode', dependencies=[Depends(authorize)])
def set_mode(m: Mode):
    with connect() as c:
        c.execute('UPDATE settings SET mode=? WHERE id=1',(m.mode,))
    return {'mode':m.mode}

@app.get('/api/state', dependencies=[Depends(authorize)])
def state():
    with connect() as c:
        mode = c.execute('SELECT mode FROM settings WHERE id=1').fetchone()[0]
        products = [dict(r) for r in c.execute('SELECT * FROM products ORDER BY name')]
        scans = [dict(r) for r in c.execute('SELECT * FROM scans ORDER BY id DESC LIMIT 20')]
        reading = c.execute('SELECT * FROM readings ORDER BY id DESC LIMIT 1').fetchone()
    return {'mode':mode,'products':products,'scans':scans,'reading':dict(reading) if reading else None}
