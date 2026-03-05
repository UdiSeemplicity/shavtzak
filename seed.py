"""Seed the database with demo data for testing."""
from dotenv import load_dotenv
load_dotenv()

from app import create_app
from app.extensions import db
from app.models.soldier import Soldier
from app.models.post import Post
from app.models.shift import ShiftTemplate
from datetime import time

app = create_app()

with app.app_context():
    # Skip if data exists
    if Soldier.query.count() > 1:
        print("Data already seeded, skipping.")
    else:
        # Clear existing demo soldier
        Soldier.query.filter_by(military_id='1234567').delete()

        # Create soldiers
        soldiers_data = [
            ('8001001', 'יוסי', 'כהן', '0501111111', 'soldier'),
            ('8001002', 'דוד', 'לוי', '0502222222', 'soldier'),
            ('8001003', 'משה', 'אברהם', '0503333333', 'soldier'),
            ('8001004', 'אבי', 'פרץ', '0504444444', 'soldier'),
            ('8001005', 'דני', 'ביטון', '0505555555', 'soldier'),
            ('8001006', 'רועי', 'מזרחי', '0506666666', 'soldier'),
            ('8001007', 'עומר', 'דהן', '0507777777', 'soldier'),
            ('8001008', 'יונתן', 'אזולאי', '0508888888', 'soldier'),
            ('8001009', 'איתי', 'שלום', '0509999999', 'commander'),
            ('8001010', 'נדב', 'גולן', '0501010101', 'soldier'),
        ]
        for mid, first, last, phone, role in soldiers_data:
            db.session.add(Soldier(
                military_id=mid, first_name=first, last_name=last,
                phone=phone, role=role
            ))

        # Create posts
        posts_data = [
            ('שער ראשי', 'guard', 'שמירה בשער הכניסה הראשי', 1),
            ('שער אחורי', 'guard', 'שמירה בשער האחורי', 1),
            ('מגדל תצפית', 'guard', 'תצפית על הגזרה', 1),
            ('סיור צפון', 'patrol', 'סיור בגזרה הצפונית', 2),
            ('סיור דרום', 'patrol', 'סיור בגזרה הדרומית', 2),
        ]
        for name, ptype, desc, req in posts_data:
            db.session.add(Post(
                name=name, post_type=ptype, description=desc,
                soldiers_required=req
            ))

        db.session.commit()
        print(f"Created {len(soldiers_data)} soldiers and {len(posts_data)} posts.")

        # Create shift templates (all days, standard 8h rotations for guard posts)
        posts = Post.query.all()
        guard_posts = [p for p in posts if p.post_type == 'guard']
        patrol_posts = [p for p in posts if p.post_type == 'patrol']

        shift_hours = [
            (time(6, 0), time(14, 0)),   # morning
            (time(14, 0), time(22, 0)),  # evening
            (time(22, 0), time(6, 0)),   # night (overnight)
        ]

        count = 0
        for day in range(7):  # All days of the week
            for post in guard_posts:
                for start, end in shift_hours:
                    db.session.add(ShiftTemplate(
                        post_id=post.id, day_of_week=day,
                        start_hour=start, end_hour=end,
                        shift_type='guard'
                    ))
                    count += 1

            # Patrol: morning and evening only
            for post in patrol_posts:
                for start, end in shift_hours[:2]:  # no night patrol
                    db.session.add(ShiftTemplate(
                        post_id=post.id, day_of_week=day,
                        start_hour=start, end_hour=end,
                        shift_type='patrol'
                    ))
                    count += 1

        db.session.commit()
        print(f"Created {count} shift templates.")

    print("Done!")
