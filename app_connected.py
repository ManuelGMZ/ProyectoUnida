from flask import Flask, request, jsonify
from flask_cors import CORS
from sqlalchemy import create_engine, Column, Integer, String, Float
from sqlalchemy.orm import declarative_base, sessionmaker
from datetime import datetime, date
import json
import re

app = Flask(__name__)
CORS(app)

# ===== Base de datos (SQLite local) =====
engine = create_engine("sqlite:///seminarios.db", connect_args={"check_same_thread": False})
Base = declarative_base()
Session = sessionmaker(bind=engine)


# ===== Modelos =====
class Evaluado(Base):
    __tablename__ = "evaluados"
    id = Column(Integer, primary_key=True)
    nombre = Column(String)
    proyecto = Column(String)
    programa = Column(String)   # 'maestria' | 'doctorado'
    seminario = Column(String)  # 'Protocolo' | 'Primer avance' | 'Segundo avance' | 'Culminación'
    fecha = Column(String, default=lambda: date.today().isoformat())  # 'YYYY-MM-DD'
    hora = Column(String, default="10:00")  # 'HH:MM'


class Evaluacion(Base):
    __tablename__ = "evaluaciones"
    id = Column(Integer, primary_key=True)
    evaluado_id = Column(Integer)  # Id del evaluado (FK lógica)
    evaluador = Column(String)
    rol = Column(String)        # 'Profesor' | 'Alumno' | 'Externo'
    proyecto = Column(String)
    programa = Column(String)   # 'maestria' | 'doctorado'
    tipo = Column(String)       # seminario
    fecha = Column(String, default=lambda: datetime.now().strftime('%Y-%m-%d %H:%M'))
    calificacion = Column(Float, default=0.0)
    comentarios = Column(String)
    respuestas = Column(String)  # JSON (clave->valor)


Base.metadata.create_all(engine)


# ===== Helpers de normalización =====
def normalize_fecha(val):
    """
    Retorna fecha ISO 'YYYY-MM-DD'.
    Acepta 'YYYY-MM-DD' o 'YYYY/MM/DD'. Si no valida, retorna hoy.
    """
    s = str(val or '').strip()
    s = s.replace('/', '-')
    m = re.match(r'^(\d{4})-(\d{1,2})-(\d{1,2})$', s)
    if not m:
        return date.today().isoformat()
    y, mo, d = map(int, m.groups())
    try:
        return date(y, mo, d).isoformat()
    except Exception:
        return date.today().isoformat()


def normalize_hora(val):
    """
    Retorna hora 24h 'HH:MM'. Acepta: '09:00', '9:00', '09:00 am', '09:00 a. m.', '9 am', '21:30', etc.
    """
    s = str(val or '').strip().lower()
    # Normalizar espacios y NBSP
    s = s.replace(' ', ' ')
    s = ' '.join(s.split())  # colapsar espacios múltiples
    # Limpiar variantes de am/pm
    repl = {
        'a. m.': 'am', 'p. m.': 'pm', 'a. m': 'am', 'p. m': 'pm',
        'a.m.': 'am', 'p.m.': 'pm', 'a.m': 'am', 'p.m': 'pm',
        ' a m': ' am', ' p m': ' pm'
    }
    for k,v in repl.items():
        s = s.replace(k, v)
    s = s.replace(' a.m', ' am').replace(' p.m', ' pm')

    m = re.match(r'^(\d{1,2}):(\d{2})\s*(am|pm)?$', s)
    if not m:
        m2 = re.match(r'^(\d{1,2})\s*(am|pm)?$', s)  # solo hora
        if not m2:
            return '10:00'
        hh = int(m2.group(1))
        ap = m2.group(2)
        mm = 0
    else:
        hh = int(m.group(1))
        mm = int(m.group(2))
        ap = m.group(3)

    if ap == 'pm' and hh < 12:
        hh += 12
    if ap == 'am' and hh == 12:
        hh = 0

    hh = max(0, min(23, hh))
    mm = max(0, min(59, mm))
    return f"{hh:02d}:{mm:02d}"


# ===== Endpoints =====
@app.route('/api/login', methods=['POST'])
def login():
    data = request.get_json(force=True, silent=True) or {}
    role = data.get('role', 'profesor')
    return jsonify({
        'ok': True,
        'token': '123456',
        'user': {'name': 'Profesor Demo', 'role': role}
    })


@app.route('/api/evaluado', methods=['POST'])
def guardar_evaluado():
    """
    Alta de un evento en la agenda (1 registro = 1 evaluado programado).
    Acepta llaves alternativas:
      - fecha | fecha_programada
      - hora  | hora_programada | horaProgramada
    """
    data = request.get_json(force=True, silent=True) or {}
    fecha_in = data.get('fecha') or data.get('fecha_programada') or date.today().isoformat()
    hora_in  = data.get('hora')  or data.get('hora_programada')  or data.get('horaProgramada') or '10:00'

    s = Session()
    nuevo = Evaluado(
        nombre   = data.get('nombre', ''),
        proyecto = data.get('proyecto', ''),
        programa = data.get('programa', ''),
        seminario= data.get('seminario', ''),
        fecha    = normalize_fecha(fecha_in),
        hora     = normalize_hora(hora_in),
    )
    s.add(nuevo)
    s.commit()
    return jsonify({'ok': True, 'id': nuevo.id, 'mensaje': 'Evaluado guardado'})


@app.route('/api/evaluados', methods=['GET'])
def obtener_evaluados():
    """Listado completo (útil para depuración)."""
    s = Session()
    evaluados = s.query(Evaluado).all()
    return jsonify([
        {
            'id': e.id,
            'nombre': e.nombre,
            'proyecto': e.proyecto,
            'programa': e.programa,
            'seminario': e.seminario,
            'fecha': normalize_fecha(e.fecha),
            'hora': normalize_hora(e.hora),
        } for e in evaluados
    ])


@app.route('/api/agenda', methods=['GET'])
def agenda_por_dia():
    """
    Agenda del día. Filtra por ?date=YYYY-MM-DD y devuelve items listos para pintar
    con hora ya normalizada por si existen filas antiguas con formato diferente.
    """
    iso = request.args.get('date')  # 'YYYY-MM-DD'
    s = Session()
    q = s.query(Evaluado)
    if iso:
        q = q.filter(Evaluado.fecha == iso)

    rows = q.all()
    # Ordenar por la hora normalizada (HH*60 + MM)
    def minutes(hhmm: str) -> int:
        hhmm = normalize_hora(hhmm)
        hh, mm = hhmm.split(':')
        return int(hh) * 60 + int(mm)

    rows.sort(key=lambda e: minutes(e.hora))

    items = [{
        'id': e.id,
        'participante': e.nombre,
        'programa': e.programa,
        'tipo': e.seminario,
        'titulo': e.proyecto,
        'hora': normalize_hora(e.hora),
    } for e in rows]

    return jsonify({ 'ok': True, 'items': items })


@app.route('/api/historial', methods=['GET'])
def historial():
    eid = request.args.get('evaluadoId')
    s = Session()
    q = s.query(Evaluacion)
    if eid:
        try:
            q = q.filter(Evaluacion.evaluado_id == int(eid))
        except Exception:
            pass
    items = [{
        'tipo': ev.tipo,
        'fecha': ev.fecha,
        'calificacion': ev.calificacion,
        'comentarios': ev.comentarios or ''
    } for ev in q.order_by(Evaluacion.id.desc()).all()]
    return jsonify({'ok': True, 'items': items})


@app.route('/api/evaluaciones', methods=['POST'])
def guardar_evaluacion():
    """
    Guarda una evaluación (las respuestas vienen en 'fila').
    Calcula una calificación normalizada a 10 (P1..P8 escala 10; P9..P12 escala 5 x2).
    """
    payload = request.get_json(force=True, silent=True) or {}
    fila = payload.get('fila', {})
    comentarios = payload.get('comentarios')

    def val(clave):
        v = fila.get(clave)
        try:
            return float(v)
        except (TypeError, ValueError):
            return None

    # Id del evaluado
    try:
        evaluado_id = int(fila.get('Evaluado - ID') or 0)
    except Exception:
        evaluado_id = None

    # Recolectar valores P1..P12
    valores = []
    for i in range(1, 13):
        v = val(f"P{i} ")
        if v is None:
            # buscar por el prefijo completo "Pi {texto}"
            k = next((k for k in fila.keys() if k.startswith(f"P{i} ")), None)
            if k:
                try:
                    v = float(fila[k])
                except Exception:
                    v = None
        valores.append(v if v is not None else 0.0)

    # Normalización a 10
    norm = 0.0
    for idx, v in enumerate(valores, start=1):
        if idx <= 8:      # 1..8 escala 10
            norm += max(0.0, min(10.0, v))
        else:             # 9..12 escala 5 => *2 a escala 10
            norm += max(0.0, min(5.0, v)) * 2.0
    calificacion = round(norm / 12.0, 1)

    ev = Evaluacion(
        evaluado_id=evaluado_id,
        evaluador=fila.get('Evaluador - Nombre', ''),
        rol=fila.get('Evaluador - Rol', ''),
        proyecto=fila.get('Título del proyecto', ''),
        programa=('maestria' if 'Maestr' in (fila.get('Programa') or '')
                  else ('doctorado' if 'Doctor' in (fila.get('Programa') or '') else '')),
        tipo=fila.get('Tipo de seminario', ''),
        calificacion=calificacion,
        comentarios=comentarios or '',
        respuestas=json.dumps({k: v for k, v in fila.items() if k.startswith('P')})
    )

    s = Session()
    s.add(ev)
    s.commit()
    return jsonify({'ok': True, 'id': ev.id})


if __name__ == '__main__':
    app.run(debug=True)