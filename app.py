"""
Munshi Box — Flask API
Run: python app.py

Endpoints:
  POST   /api/sessions/start                 Start conversation
  POST   /api/sessions/<id>/chat             Text chat turn (REST)
  POST   /api/sessions/<id>/end              Force-end, generate slip
  GET    /api/sessions/<id>/slip             Fetch slip
  GET    /api/sessions/<id>                  Session details
  GET    /api/sessions/                      List sessions (admin)

  POST   /api/documents/<id>/check           Upload docs → OCR mismatch check
  GET    /api/documents/<id>/mismatches      Get mismatch results

  GET    /api/schemes/                       List all schemes
  GET    /api/schemes/<id>                   Get one scheme
  POST   /api/schemes/                       Add scheme
  PUT    /api/schemes/<id>                   Update scheme
  DELETE /api/schemes/<id>                   Delete scheme
  GET    /api/schemes/offline/export         Export for SD card
  POST   /api/schemes/seed                   Seed from data/schemes.json

  GET    /api/dashboard/                     Overview counts
  GET    /api/dashboard/blocks               What's blocking people
  GET    /api/dashboard/languages            Language breakdown
  POST   /api/dashboard/fee-demand           Report fee demand

  POST   /api/followup/register              Register phone for reminder
  GET    /api/followup/due                   Reminders due today
  POST   /api/followup/mark                  Mark reminder sent
  DELETE /api/followup/<id>                  Opt out

  WS     /socket.io/                         WebSocket (flask-socketio)
    Events in:  join_session, audio_chunk, end_recording, mqtt_trigger
    Events out: ready, reply, error
"""
from flask import Flask, send_from_directory
import os
from flask_cors import CORS
import config

from routes.sessions  import bp as sessions_bp
from routes.schemes   import bp as schemes_bp
from routes.dashboard import bp as dashboard_bp
from routes.documents import bp as documents_bp
from routes.followup  import bp as followup_bp
from routes.grievances import bp as grievances_bp
from routes.audio_ws  import init_socketio


def create_app():
    app = Flask(__name__)
    app.secret_key = config.SECRET_KEY
    CORS(app)

    app.register_blueprint(sessions_bp)
    app.register_blueprint(schemes_bp)
    app.register_blueprint(dashboard_bp)
    app.register_blueprint(documents_bp)
    app.register_blueprint(followup_bp)
    app.register_blueprint(grievances_bp)

    socketio = init_socketio(app)
    app.socketio = socketio
    return app, socketio


app, socketio = create_app()


WEB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")


@app.get("/")
def kiosk():
    return send_from_directory(WEB_DIR, "index.html")


@app.get("/health")
def health():
    from models import db
    db.command("ping")
    return {"status": "ok", "db": "connected"}


if __name__ == "__main__":
    socketio.run(app, host="0.0.0.0", port=config.PORT, debug=config.DEBUG,
                 use_reloader=False, allow_unsafe_werkzeug=True)
