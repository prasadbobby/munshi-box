import certifi
from pymongo import MongoClient
from config import MONGO_URI, DB_NAME

_client = MongoClient(MONGO_URI, tlsCAFile=certifi.where())
db      = _client[DB_NAME]

# Collections
sessions   = db["sessions"]
schemes    = db["schemes"]
analytics  = db["analytics"]
followups  = db["followups"]
grievances = db["grievances"]
