from app.extensions import db


class SiteSettings(db.Model):
    """Global site-wide settings (single row)."""
    __tablename__ = 'site_settings'

    id = db.Column(db.Integer, primary_key=True)
    maintenance_mode = db.Column(db.Boolean, default=False, nullable=False)

    @staticmethod
    def get():
        """Return the singleton settings row, creating it if needed."""
        row = db.session.get(SiteSettings, 1)
        if row is None:
            row = SiteSettings(id=1, maintenance_mode=False)
            db.session.add(row)
            db.session.commit()
        return row
