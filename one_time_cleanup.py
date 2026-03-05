from dotenv import load_dotenv
load_dotenv()

from app import create_app
from app.extensions import db
from app.models.assignment import ShiftAssignment
from app.models.soldier import Soldier

app = create_app()

with app.app_context():
    stale = ShiftAssignment.query.join(Soldier).filter(Soldier.is_active == False).all()
    for a in stale:
        db.session.delete(a)
    db.session.commit()
    print(f"Removed {len(stale)} stale assignments")
