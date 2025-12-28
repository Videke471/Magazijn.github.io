from flask import Flask, render_template, request, redirect, url_for, flash, make_response, jsonify, session
from markupsafe import Markup
from flask_sqlalchemy import SQLAlchemy
from flask_migrate import Migrate
from datetime import datetime
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, Flowable
from dateutil.relativedelta import relativedelta   # voor +1 maand
from reportlab.lib.pagesizes import A4
from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet
from io import BytesIO
from sqlalchemy import func, case, asc
import os
import shutil
from datetime import datetime
import sys
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas
from flask import send_file
import io
import re
from sqlalchemy import desc

app = Flask(__name__)
app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///stockprint.db"
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
app.config["SECRET_KEY"] = "dev"

db = SQLAlchemy(app)
migrate = Migrate(app, db)


def parse_qty(value):
    """Probeer een string zoals '150 m', '200g', '50min', '50in', '€12,50' om te zetten naar float."""
    if not value:
        return 0.0
    s = str(value).lower().strip()

    # bekende eenheden eruit filteren
    for unit in ["min", "kg", "g", "m", "in", "€"]:
        s = s.replace(unit, "")

    # enkel cijfers, . en , behouden
    s = re.sub(r"[^0-9\.,-]", "", s)
    s = s.replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return 0.0


@app.route("/shutdown", methods=["POST"])
def shutdown():
    func = request.environ.get("werkzeug.server.shutdown")
    if func is None:
        os._exit(0)  # fallback
    func()
    return "Server wordt afgesloten..."
    
    
    
@app.route("/backup")
def backup_database():
    # Pad naar de echte database in Flask instance folder
    db_path = os.path.join(app.instance_path, "stockprint.db")
    backup_dir = os.path.join(os.getcwd(), "backups")

    # map aanmaken indien nog niet bestaat
    os.makedirs(backup_dir, exist_ok=True)

    # unieke bestandsnaam met timestamp
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_path = os.path.join(backup_dir, f"backup_{timestamp}.db")

    # kopie maken
    shutil.copy2(db_path, backup_path)

    flash(f"Backup gemaakt: {backup_path}", "success")
    return redirect(url_for("dashboard"))



# ---------- MODELLEN ----------
class Item(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    artikel = db.Column(db.String(120))
    modelnummer = db.Column(db.String(120))
    type = db.Column(db.String(120))
    aantal = db.Column(db.Integer, default=0)
    waarde = db.Column(db.String(120))
    spanning = db.Column(db.String(120))
    kleur = db.Column(db.String(20))   # hex kleurcode bv. #ff0000

    naam = db.Column(db.String(120), nullable=True)
    categorie = db.Column(db.String(100))
    voorraad = db.Column(db.Float, default=0)
    prijs = db.Column(db.Float, default=0)
    bestel_url = db.Column(db.String(250))
    notities = db.Column(db.Text)
    eenheid = db.Column(db.String(50), default="st")
    minimum_stock = db.Column(db.Float, default=0)
    besteld = db.Column(db.Boolean, default=False)





class Filament(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    naam = db.Column(db.String(120), nullable=False)
    prijs_per_kg = db.Column(db.Float, default=0)
    lengte_per_kg = db.Column(db.Float, default=330)
    voorraad_kg = db.Column(db.Float, default=0)   # opslag in kg
    minimum_stock = db.Column(db.Float, default=0)
    kleur = db.Column(db.String(20))
    besteld = db.Column(db.Boolean, default=False)

    @property
    def voorraad_meter(self):
        return (self.voorraad_kg or 0) * (self.lengte_per_kg or 0)

    @property
    def minimum_stock_meter(self):
        return (self.minimum_stock or 0) * (self.lengte_per_kg or 0)


class Resin(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    naam = db.Column(db.String(100), nullable=False)
    prijs_per_kg = db.Column(db.Float, nullable=False)        # prijs per kg
    voorraad_kg = db.Column(db.Float, nullable=False, default=0.0)  # voorraad in kg
    minimum_stock_kg = db.Column(db.Float, nullable=False, default=0.0)  # minimum voorraad in kg
    kleur = db.Column(db.String(10))  # hex kleur of tekst
    besteld = db.Column(db.Boolean, default=False)
    
    
class Project(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    naam = db.Column(db.String(120), nullable=False)
    datum = db.Column(db.DateTime, default=datetime.utcnow)
    omschrijving = db.Column(db.Text)
    klant = db.relationship("ProjectKlant", back_populates="project", uselist=False)
    korting = db.Column(db.Float, default=0.0)  # in €
    korting_enabled = db.Column(db.Boolean, default=False)   # ✅ nieuw veld
    btw_percentage = db.Column(db.Float, default=21.0)  # standaard 21%
    btw_enabled = db.Column(db.Boolean, default=True)   # ✅ BTW aan/uit
    parent_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=True)

    # ✅ Nieuw veld om te archiveren
    is_archived = db.Column(db.Boolean, default=False)

    # ✅ Relaties
    eenmalige_items = db.relationship(
        "ProjectEenmaligItem",
        back_populates="project",
        cascade="all, delete-orphan"
    )
    werkuren_regels = db.relationship(
        "ProjectWerkUur",
        back_populates="project",
        cascade="all, delete-orphan"
    )
    parent = db.relationship(
        "Project",
        remote_side=[id],
        backref="subprojecten"
    )



class ProjectItem(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id", ondelete="CASCADE"))
    item_id = db.Column(db.Integer, db.ForeignKey("item.id", ondelete="CASCADE"))
    hoeveelheid = db.Column(db.Float, default=0)
    prijs_snapshot = db.Column(db.Float, default=0)
    kleur = db.Column(db.String(7))  # gekozen kleur (indien LED)

    project = db.relationship("Project", backref=db.backref("regels", cascade="all, delete-orphan"))
    item = db.relationship("Item", backref=db.backref("projectitems", cascade="all, delete-orphan"))

class ProjectFilament(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id", ondelete="CASCADE"))
    filament_id = db.Column(db.Integer, db.ForeignKey("filament.id", ondelete="CASCADE"))
    lengte_meter = db.Column(db.Float, default=0)
    prijs_snapshot = db.Column(db.Float, default=0)

    project = db.relationship("Project", backref=db.backref("filament_regels", cascade="all, delete-orphan"))
    filament = db.relationship("Filament", backref=db.backref("projectfilaments", cascade="all, delete-orphan"))

class ProjectResin(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id", ondelete="CASCADE"))
    resin_id = db.Column(db.Integer, db.ForeignKey("resin.id", ondelete="CASCADE"))
    gewicht_gram = db.Column(db.Float, default=0)
    prijs_snapshot = db.Column(db.Float, default=0)

    project = db.relationship("Project", backref=db.backref("resin_regels", cascade="all, delete-orphan"))
    resin = db.relationship("Resin", backref=db.backref("projectresins", cascade="all, delete-orphan"))

class Apparaat(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    naam = db.Column(db.String(120), nullable=False)
    vermogen_watt = db.Column(db.Float, default=0)


class Elektriciteit(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    prijs_kwh = db.Column(db.Float, nullable=False)




class ProjectWerkUur(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=False)
    minuten = db.Column(db.Float, nullable=False, default=0.0)
    uurtarief_snapshot = db.Column(db.Float, nullable=False, default=0.0)

    project = db.relationship("Project", back_populates="werkuren_regels")

    
class WerkUurTarief(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    bedrag_per_uur = db.Column(db.Float, nullable=False)  # bv. €30/uur
    datum_ingesteld = db.Column(db.DateTime, default=datetime.utcnow)

class ProjectEenmaligItem(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=False)
    naam = db.Column(db.String(100), nullable=False)
    hoeveelheid = db.Column(db.Float, nullable=False, default=1.0)
    prijs_snapshot = db.Column(db.Float, nullable=False, default=0.0)

    project = db.relationship("Project", back_populates="eenmalige_items")

class FactuurInstellingen(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    naam = db.Column(db.String(200))
    adres = db.Column(db.String(300))
    telefoon = db.Column(db.String(50))
    website = db.Column(db.String(200))
    btw = db.Column(db.String(50))
    mail = db.Column(db.String(200))
    logo_bestand = db.Column(db.String(300))  # bestandsnaam/logo pad
    
class ProjectKlant(db.Model):
    __tablename__ = "project_klanten"

    id = db.Column(db.Integer, primary_key=True)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=False, unique=True)

    naam = db.Column(db.String(200))
    adres = db.Column(db.String(200))
    telefoon = db.Column(db.String(50))
    email = db.Column(db.String(120))
    btw = db.Column(db.String(50))
    


    project = db.relationship("Project", back_populates="klant")


class Verf(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    naam = db.Column(db.String(120), nullable=False)
    kleur = db.Column(db.String(20))  # hex kleur
    besteld = db.Column(db.Boolean, default=False)  # staat verfje in bestellijst?


# Hulpfunctie: blokje voor de kleur in tabelcel (gecentreerd)
class ColorBox(Flowable):
    def __init__(self, hexcolor, box_size=12, cell_size=20):
        super().__init__()
        self.hexcolor = hexcolor or "#FFFFFF"
        self.box_size = box_size      # effectieve grootte van het gekleurde blokje
        self.width = cell_size        # breedte die de tabelcel moet reserveren
        self.height = cell_size       # hoogte die de tabelcel moet reserveren

    def draw(self):
        # Bereken offset zodat blokje in het midden komt
        x = (self.width - self.box_size) / 2
        y = (self.height - self.box_size) / 2
        self.canv.saveState()
        self.canv.setFillColor(self.hexcolor)
        self.canv.setStrokeColor(colors.black)
        self.canv.rect(x, y, self.box_size, self.box_size, fill=1, stroke=1)
        self.canv.restoreState()


# ---------- ROUTES ----------
@app.route("/")
def index():
    return redirect(url_for("dashboard"))

# ----- Dashboard -----
@app.route("/dashboard")
def dashboard():
    projecten = Project.query.count()
    items = Item.query.count()
    filaments = Filament.query.count()
    resins = Resin.query.count()
    apparaten = Apparaat.query.count()

    # 🔹 lage voorraad
    low_items = (
        Item.query
        .filter(Item.voorraad <= Item.minimum_stock)
        .order_by(func.lower(Item.artikel).asc())
        .all()
    )
    low_filaments = (
        Filament.query
        .filter(Filament.voorraad_kg <= Filament.minimum_stock)
        .order_by(func.lower(Filament.naam).asc())
        .all()
    )
    low_resins = (
        Resin.query
        .filter(Resin.voorraad_kg <= Resin.minimum_stock_kg)
        .order_by(func.lower(Resin.naam).asc())
        .all()
    )

    # 🔹 reeds besteld
    besteld_items = (
        Item.query
        .filter(Item.besteld == True)
        .order_by(func.lower(Item.artikel).asc())
        .all()
    )
    besteld_filaments = (
        Filament.query
        .filter(Filament.besteld == True)
        .order_by(func.lower(Filament.naam).asc())
        .all()
    )
    besteld_resins = (
        Resin.query
        .filter(Resin.besteld == True)
        .order_by(func.lower(Resin.naam).asc())
        .all()
    )

    # totale waarde
    waarde = db.session.query(func.sum(Item.voorraad * Item.prijs)).scalar() or 0
    
    verfjes = Verf.query.order_by(func.lower(Verf.naam).asc()).all()
    verf_besteld = Verf.query.filter(Verf.besteld > 0).order_by(func.lower(Verf.naam).asc()).all()

    return render_template(
        "dashboard.html",
        projecten=projecten,
        items=items,
        filaments=filaments,
        resins=resins,
        apparaten=apparaten,
        low_items=low_items,
        low_filaments=low_filaments,
        low_resins=low_resins,
        besteld_items=besteld_items,
        besteld_filaments=besteld_filaments,
        besteld_resins=besteld_resins,
        waarde=waarde,
        verfjes=verfjes,
        verf_besteld=verf_besteld
    )

# Nieuw verfje
@app.route("/verf/new", methods=["POST"])
def verf_new():
    naam = request.form.get("naam")
    kleur = request.form.get("kleur") or "#000000"
    if not naam:
        flash("⚠ Naam is verplicht", "danger")
        return redirect(url_for("dashboard"))

    v = Verf(naam=naam, kleur=kleur)
    db.session.add(v)
    db.session.commit()
    flash(f"🎨 Verfje '{naam}' toegevoegd!", "success")
    return redirect(url_for("dashboard"))


# Naam aanpassen
@app.route("/verf/edit/<int:verf_id>", methods=["POST"])
def verf_edit(verf_id):
    v = Verf.query.get_or_404(verf_id)
    nieuwe_naam = request.form.get("naam")
    if nieuwe_naam:
        v.naam = nieuwe_naam
        db.session.commit()
        flash("✏️ Verfje aangepast", "info")
    return redirect(url_for("dashboard"))


# Markeer verf als besteld
@app.route("/verf/bestel/<int:verf_id>", methods=["POST"])
def verf_bestel(verf_id):
    v = Verf.query.get_or_404(verf_id)
    v.besteld = True
    db.session.commit()
    flash(f"📋 Verfje '{v.naam}' toegevoegd aan bestellijst", "info")
    return redirect(url_for("dashboard"))


# Ontvangen uit bestellijst = definitief verwijderen
@app.route("/verf/ontvangen/<int:verf_id>", methods=["POST"])
def verf_ontvangen(verf_id):
    v = Verf.query.get_or_404(verf_id)
    db.session.delete(v)
    db.session.commit()
    flash(f"✅ Verfje '{v.naam}' ontvangen en verwijderd", "success")
    return redirect(url_for("dashboard"))

from reportlab.lib.units import cm
from reportlab.platypus import Table, TableStyle
from reportlab.graphics.shapes import Rect
from reportlab.platypus import Flowable

# Hulpfunctie: blokje voor de kleur
class ColorBox(Flowable):
    def __init__(self, hexcolor, size=12):
        super().__init__()
        self.hexcolor = hexcolor or "#FFFFFF"
        self.size = size

    def draw(self):
        self.canv.setFillColor(self.hexcolor)
        self.canv.rect(0, 0, self.size, self.size, fill=1, stroke=1)


# Verf verwijderen
@app.route("/verf/delete/<int:verf_id>", methods=["POST"])
def verf_delete(verf_id):
    v = Verf.query.get_or_404(verf_id)
    db.session.delete(v)
    db.session.commit()
    flash(f"🗑️ Verfje '{v.naam}' verwijderd.", "warning")
    return redirect(url_for("dashboard"))

@app.route("/verf/pdf")
def verf_pdf():
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer, pagesize=A4,
        rightMargin=40, leftMargin=40,
        topMargin=60, bottomMargin=40
    )
    styles = getSampleStyleSheet()
    elems = []

    elems.append(Paragraph("🎨 Verfjes Overzicht", styles["Title"]))
    elems.append(Spacer(1, 20))

    verfjes = Verf.query.order_by(Verf.naam.asc()).all()

    # Header
    data = [["Kleur", "Naam", "Besteld?"]]

    # Data rows
    for v in verfjes:
        data.append(["", v.naam, "Ja" if v.besteld else "Nee"])

    # Table
    table = Table(data, colWidths=[50, 300, 80], rowHeights=20)

    # Basisstijl
    style = TableStyle([
        ("GRID", (0, 0), (-1, -1), 0.5, colors.black),
        ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),  # header
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("ALIGN", (1, 0), (-1, -1), "CENTER"),  # alleen tekst centreren, niet de kleurkolom
    ])

    # Kleurcellen + bestelde rij donkergrijs
    for i, v in enumerate(verfjes, start=1):  # start=1 = skip header
        if v.kleur:
            try:
                style.add("BACKGROUND", (0, i), (0, i), colors.HexColor(v.kleur))
            except:
                pass
        if v.besteld:
            style.add("BACKGROUND", (0, i), (-1, i), colors.darkgrey)

    table.setStyle(style)
    elems.append(table)

    doc.build(elems)
    buffer.seek(0)
    return send_file(
        buffer,
        as_attachment=True,
        download_name="verfjes.pdf",
        mimetype="application/pdf"
    )







@app.route("/magazijn", methods=["GET", "POST"])
def magazijn():
    if request.method == "POST":
        artikel = request.form["artikel"].strip()
        modelnummer = request.form.get("modelnummer") or None
        type_ = request.form.get("type") or None
        waarde = request.form.get("waarde") or None
        spanning = request.form.get("spanning") or None
        kleur = request.form.get("kleur") or None

        prijs = float(request.form.get("prijs") or 0)
        voorraad = float(request.form.get("voorraad") or 0)
        bestel_url = request.form.get("bestel_url")
        notities = request.form.get("notities")
        eenheid = request.form.get("eenheid") or "st"
        minimum_stock = float(request.form.get("minimum_stock") or 0)

        # 🔍 Check of item al bestaat
        bestaand = Item.query.filter_by(
            artikel=artikel,
            modelnummer=modelnummer,
            type=type_,
            waarde=waarde,
            spanning=spanning,
            kleur=kleur
        ).first()

        if bestaand:
            flash(f"⚠ Item '{artikel}' bestaat al en kan niet opnieuw toegevoegd worden.", "danger")
        else:
            # 🚀 Nieuw item aanmaken
            i = Item(
                artikel=artikel,
                modelnummer=modelnummer,
                type=type_,
                waarde=waarde,
                spanning=spanning,
                kleur=kleur,
                prijs=prijs,
                voorraad=voorraad,
                bestel_url=bestel_url,
                notities=notities,
                eenheid=eenheid,
                minimum_stock=minimum_stock
            )
            db.session.add(i)
            db.session.commit()
            flash("✅ Nieuw item toegevoegd", "success")

        return redirect(url_for("magazijn"))

    # ✅ alfabetisch sorteren op artikel
    items = Item.query.order_by(func.lower(Item.artikel).asc()).all()

    artikelen = (
        db.session.query(Item.artikel)
        .distinct()
        .order_by(func.lower(Item.artikel).asc())
        .all()
    )
    artikelen = [row[0] for row in artikelen]

    return render_template("items.html", items=items, artikelen=artikelen)



@app.route("/items/<int:item_id>/besteld", methods=["POST"])
def mark_item_besteld(item_id):
    item = Item.query.get_or_404(item_id)
    item.besteld = True
    db.session.commit()
    flash(f"✅ {item.artikel} gemarkeerd als besteld.", "success")
    return redirect(url_for("dashboard"))

@app.route("/item/<int:item_id>/ontvangen", methods=["POST"])
def item_ontvangen(item_id):
    item = Item.query.get_or_404(item_id)

    try:
        aantal = float(request.form.get("aantal") or 0)
    except:
        flash("❌ Ongeldige hoeveelheid", "danger")
        return redirect(url_for("dashboard"))

    if aantal <= 0:
        flash("❌ Hoeveelheid moet groter zijn dan 0", "danger")
        return redirect(url_for("dashboard"))

    # Voeg toe aan voorraad
    item.voorraad += aantal
    item.besteld = False   # uit besteld halen
    db.session.commit()

    flash(f"✅ {aantal} {item.eenheid} toegevoegd aan {item.artikel}", "success")
    return redirect(url_for("dashboard"))

# ---- Filament besteld markeren
@app.post("/filament/<int:filament_id>/besteld")
def mark_filament_besteld(filament_id):
    f = Filament.query.get_or_404(filament_id)
    f.besteld = True
    db.session.commit()
    flash(f"Filament '{f.naam}' gemarkeerd als besteld.", "info")
    return redirect(url_for("dashboard"))

# ---- Resin besteld markeren
@app.post("/resin/<int:resin_id>/besteld")
def mark_resin_besteld(resin_id):
    r = Resin.query.get_or_404(resin_id)
    r.besteld = True
    db.session.commit()
    flash(f"Resin '{r.naam}' gemarkeerd als besteld.", "info")
    return redirect(url_for("dashboard"))

@app.route("/filament/<int:filament_id>/ontvangen", methods=["POST"])
def filament_ontvangen(filament_id):
    f = Filament.query.get_or_404(filament_id)
    kg = float(request.form.get("kg", 0) or 0)
    f.voorraad_kg += kg
    f.besteld = False
    db.session.commit()
    return redirect(url_for("dashboard"))

@app.route("/resin/<int:resin_id>/ontvangen", methods=["POST"])
def resin_ontvangen(resin_id):
    r = Resin.query.get_or_404(resin_id)
    kg = float(request.form.get("kg", 0) or 0)
    r.voorraad_kg += kg
    r.besteld = False
    db.session.commit()
    return redirect(url_for("dashboard"))

@app.route("/filament/<int:filament_id>/undo", methods=["POST"])
def undo_filament_besteld(filament_id):
    f = Filament.query.get_or_404(filament_id)
    f.besteld = False
    db.session.commit()
    return redirect(url_for("dashboard"))

@app.route("/resin/<int:resin_id>/undo", methods=["POST"])
def undo_resin_besteld(resin_id):
    r = Resin.query.get_or_404(resin_id)
    r.besteld = False
    db.session.commit()
    return redirect(url_for("dashboard"))

# ----- Projecten -----



@app.route("/projects")
def project_list():
    projects = (
        Project.query
        .filter(Project.is_archived == False)
        .filter(Project.parent_id.is_(None))   # alleen hoofdprojecten
        .order_by(desc(Project.datum))
        .all()
    )
    return render_template("projects.html", projects=projects)



@app.route("/projects/new", methods=["GET", "POST"])
def project_new():
    parent_id = request.args.get("parent_id")

    if request.method == "POST":
        raw_parent_id = request.form.get("parent_id")
        parent_id = int(raw_parent_id) if raw_parent_id else None

        p = Project(
            naam=request.form["naam"],
            omschrijving=request.form.get("omschrijving"),
            parent_id=parent_id
        )
        db.session.add(p)
        db.session.commit()
        flash("Project aangemaakt", "success")

        if parent_id:
            return redirect(url_for("project_subprojects", project_id=parent_id))

        return redirect(url_for("project_list"))

    return render_template("project_form.html", parent_id=parent_id)



@app.route("/project/<int:project_id>/subprojecten")
def project_subprojects(project_id):
    project = Project.query.get_or_404(project_id)

    subprojecten = (
        Project.query
        .filter(Project.parent_id == project.id)
        .order_by(Project.datum.desc())
        .all()
    )

    return render_template(
        "project_subprojecten.html",
        project=project,
        subprojecten=subprojecten
    )

    
@app.route("/projects/<int:project_id>/archive")
def project_archive(project_id):
    pr = Project.query.get_or_404(project_id)
    pr.is_archived = True
    db.session.commit()
    flash("📦 Project gearchiveerd", "info")
    return redirect(url_for("project_list"))
    
@app.route("/projects/archive")
def projects_archive():
    projects = Project.query.filter_by(is_archived=True).all()
    return render_template("projects_archive.html", projects=projects)
    
    
    
@app.route("/projects/<int:project_id>/archive_toggle")
def project_archive_toggle(project_id):
    pr = Project.query.get_or_404(project_id)
    pr.is_archived = not pr.is_archived
    db.session.commit()
    flash("🔄 Projectstatus aangepast", "info")

    # check waar we vandaan komen
    next_page = request.args.get("next", "project_list")
    if next_page == "archive":
        return redirect(url_for("projects_archive"))
    return redirect(url_for("project_list"))




    

@app.route("/projects/<int:project_id>/restore")
def project_restore(project_id):
    pr = Project.query.get_or_404(project_id)
    pr.is_archived = False
    db.session.commit()
    flash("♻️ Project teruggezet naar actief", "success")
    return redirect(url_for("project_archive"))

    

# ----- Project detail -----
@app.route("/project/<int:project_id>")
def project_detail(project_id):
    project = Project.query.get_or_404(project_id)

    # Subtotals
    totaal_materiaal = sum(r.hoeveelheid * r.prijs_snapshot for r in project.regels)
    totaal_filament  = sum(f.lengte_meter * f.prijs_snapshot for f in project.filament_regels)
    totaal_resin     = sum(r.gewicht_gram * r.prijs_snapshot for r in project.resin_regels)
    totaal_eenmalig  = sum(r.hoeveelheid * r.prijs_snapshot for r in project.eenmalige_items)
    totaal_apparaten = sum((a.vermogen_snapshot/1000) * a.uren * a.stroomprijs_snapshot
                           for a in project.apparaat_regels)
    totaal_werkuren  = sum((w.minuten/60) * w.uurtarief_snapshot
                           for w in project.werkuren_regels)

    # Verbruik filament/resin
    filament_totaal_m  = sum(f.lengte_meter for f in project.filament_regels)
    filament_totaal_kg = filament_totaal_m * 0.003
    resin_totaal_g     = sum(r.gewicht_gram for r in project.resin_regels)
    resin_totaal_kg    = resin_totaal_g / 1000.0

    # ✅ Aparte totale tijd voor APPARATEN
    ap_min_total      = sum(int(a.uren * 60) for a in project.apparaat_regels)
    ap_dagen, ap_rest = divmod(ap_min_total, 24*60)
    ap_uren, ap_minuten = divmod(ap_rest, 60)

    # ✅ Aparte totale tijd voor WERKUREN
    w_min_total      = sum(int(w.minuten) for w in project.werkuren_regels)
    w_dagen, w_rest  = divmod(w_min_total, 24*60)
    w_uren, w_minuten = divmod(w_rest, 60)

    # (Optioneel) gezamenlijke totale tijd voor gebruik elders op de pagina
    totaal_minuten = ap_min_total + w_min_total
    dagen, rest    = divmod(int(totaal_minuten), 24*60)
    uren, minuten  = divmod(rest, 60)

    # Projecttotaal
    totaal_project = (totaal_materiaal + totaal_filament + totaal_resin +
                      totaal_apparaten + totaal_werkuren + totaal_eenmalig)

    # Data voor dropdowns
    items      = Item.query.all()
    filaments  = Filament.query.all()
    resins     = Resin.query.all()
    apparaten  = Apparaat.query.all()
    artikelen  = [a[0] for a in db.session.query(Item.artikel).distinct().all() if a[0]]

    return render_template(
        "project_detail.html",
        project=project,
        artikelen=artikelen,
        items=items,
        filaments=filaments,
        resins=resins,
        apparaten=apparaten,
        totaal_materiaal=totaal_materiaal,
        totaal_filament=totaal_filament,
        totaal_resin=totaal_resin,
        totaal_apparaten=totaal_apparaten,
        totaal_werkuren=totaal_werkuren,
        totaal_eenmalig=totaal_eenmalig,
        totaal_project=totaal_project,
        filament_totaal_m=filament_totaal_m,
        filament_kg=filament_totaal_kg,
        resin_totaal_g=resin_totaal_g,
        resin_kg=resin_totaal_kg,

        # 👇 nieuw: aparte totalen
        ap_dagen=ap_dagen, ap_uren=ap_uren, ap_minuten=ap_minuten,
        w_dagen=w_dagen,   w_uren=w_uren,   w_minuten=w_minuten,

        # (optioneel) gezamenlijke totaal
        dagen=dagen, uren=uren, minuten=minuten,
    )







class ProjectApparaat(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"))
    apparaat_id = db.Column(db.Integer, db.ForeignKey("apparaat.id"))
    uren = db.Column(db.Float, default=0)

    vermogen_snapshot = db.Column(db.Float, default=0)       # W op moment van toevoegen
    stroomprijs_snapshot = db.Column(db.Float, default=0)    # €/kWh op moment van toevoegen

    project = db.relationship("Project", backref="apparaat_regels")
    apparaat = db.relationship("Apparaat")


@app.route("/projects/<int:project_id>/delete")
def project_delete(project_id):
    project = Project.query.get_or_404(project_id)

    # 🔹 check: bevat project zelf data?
    heeft_data = any([
        project.regels,
        project.filament_regels,
        project.resin_regels,
        project.apparaat_regels,
        project.eenmalige_items,
        project.werkuren_regels
    ])

    if heeft_data:
        flash(
            "❌ Project is niet leeg. Verwijder eerst alle items, filament, resin, apparaten en werkuren.",
            "danger"
        )
        return redirect(url_for("project_detail", project_id=project.id))

    # 🔹 check: heeft dit project subprojecten?
    subprojecten = Project.query.filter_by(parent_id=project.id).all()

    if subprojecten:
        flash(
            "❌ Dit project heeft nog subprojecten. Verwijder eerst alle subprojecten.",
            "danger"
        )
        return redirect(url_for("project_detail", project_id=project.id))

    # ✅ veilig verwijderen
    parent_id = project.parent_id
    db.session.delete(project)
    db.session.commit()

    flash("✅ Project verwijderd.", "success")

    # terug naar juiste lijst
    if parent_id:
        return redirect(url_for("project_subprojects", project_id=parent_id))
    return redirect(url_for("project_list"))




@app.route("/projects/<int:project_id>/edit", methods=["GET", "POST"])
def project_edit(project_id):
    project = Project.query.get_or_404(project_id)

    # 🔹 alle hoofdprojecten (dus GEEN subprojecten)
    hoofdprojecten = (
        Project.query
        .filter(Project.parent_id.is_(None))
        .filter(Project.id != project.id)  # zichzelf uitsluiten
        .order_by(Project.naam.asc())
        .all()
    )

    if request.method == "POST":
        project.naam = request.form.get("naam")
        project.omschrijving = request.form.get("omschrijving")
        project.parent_id = request.form.get("parent_id") or None

        db.session.commit()
        flash("✅ Project bijgewerkt!", "success")

        # netjes terug
        if project.parent_id:
            return redirect(url_for("project_subprojects", project_id=project.parent_id))
        return redirect(url_for("project_list"))

    return render_template(
        "project_edit.html",
        project=project,
        hoofdprojecten=hoofdprojecten
    )



@app.route("/projects/<int:project_id>/export")
def project_export(project_id):
    pr = Project.query.get_or_404(project_id)

    buffer = BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4)
    styles = getSampleStyleSheet()
    elements = []

    elements.append(Paragraph(f"Project: {pr.naam}", styles["Title"]))
    elements.append(Spacer(1, 12))

    data = [["Type", "Naam", "Hoeveelheid", "Prijs"]]

    for r in pr.regels:
        data.append(["Item", r.item.naam, str(r.hoeveelheid), f"€ {r.prijs_snapshot:.2f}"])
    for f in pr.filament_regels:
        data.append(["Filament", f.filament.naam, f"{f.lengte_meter} m", f"€ {f.prijs_snapshot:.2f}"])
    for r in pr.resin_regels:
        data.append(["Resin", r.resin.naam, f"{r.gewicht_gram} g", f"€ {r.prijs_snapshot:.2f}"])

    t = Table(data)
    t.setStyle(TableStyle([
        ("BACKGROUND", (0,0), (-1,0), colors.grey),
        ("TEXTCOLOR", (0,0), (-1,0), colors.whitesmoke),
        ("ALIGN", (0,0), (-1,-1), "CENTER"),
        ("FONTNAME", (0,0), (-1,0), "Helvetica-Bold"),
        ("BOTTOMPADDING", (0,0), (-1,0), 12),
        ("BACKGROUND", (0,1), (-1,-1), colors.beige),
        ("GRID", (0,0), (-1,-1), 1, colors.black),
    ]))
    elements.append(t)

    doc.build(elements)
    pdf = buffer.getvalue()
    buffer.close()

    response = make_response(pdf)
    response.headers["Content-Type"] = "application/pdf"
    response.headers["Content-Disposition"] = f"inline; filename=project_{project_id}.pdf"
    return response

@app.route("/project/<int:project_id>/add_item", methods=["POST"])
def project_add_item(project_id):
    project = Project.query.get_or_404(project_id)

    # Veilig item_id ophalen
    item_id_str = request.form.get("item_id", "").strip()
    if not item_id_str.isdigit():
        flash("⚠ Geen geldig item geselecteerd. Kies eerst een artikel/model/type/kleur.", "danger")
        return redirect(url_for("project_detail", project_id=project.id))

    item_id = int(item_id_str)
    hoeveelheid = float(request.form.get("hoeveelheid") or 0)

    if hoeveelheid <= 0:
        flash("⚠ Voer een geldige hoeveelheid in.", "danger")
        return redirect(url_for("project_detail", project_id=project.id))

    item = Item.query.get(item_id)
    if not item:
        flash("⚠ Geen uniek item gevonden. Controleer de selectie (artikel/model/type/kleur).", "danger")
        return redirect(url_for("project_detail", project_id=project.id))

    # Nieuw project-item maken
    pi = ProjectItem(
        project_id=project.id,
        item_id=item.id,
        hoeveelheid=hoeveelheid,
        prijs_snapshot=item.prijs
    )
    db.session.add(pi)

    # 📉 Voorraad verminderen
    if item.voorraad is not None:
        item.voorraad = max(item.voorraad - hoeveelheid, 0)

    db.session.commit()

    # 🔔 Mooie melding met volledige cascade-naam
    parts = [item.artikel]
    if item.modelnummer: parts.append(f"[{item.modelnummer}]")
    if item.type: parts.append(f"({item.type})")
    if item.waarde: parts.append(item.waarde)
    if item.spanning: parts.append(item.spanning)

    item_naam = " ".join(parts)

    if item.kleur:
        item_naam += f""" <span style="
            display:inline-block;width:15px;height:15px;border-radius:50%;
            border:1px solid #000;background:{item.kleur};
            vertical-align:middle;margin-left:5px;"></span>"""

    flash(Markup(f"✅ {hoeveelheid} {item.eenheid} van {item_naam} toegevoegd aan project en voorraad aangepast."), "success")
    return redirect(url_for("project_detail", project_id=project.id))





@app.route("/project/<int:project_id>/add_filament", methods=["POST"])
def project_add_filament(project_id):
    project = Project.query.get_or_404(project_id)

    filament_id_str = request.form.get("filament_id", "").strip()
    if not filament_id_str.isdigit():
        flash("⚠ Kies eerst een filament en kleur.", "danger")
        return redirect(url_for("project_detail", project_id=project.id))

    lengte = float(request.form.get("lengte") or 0)
    if lengte <= 0:
        flash("⚠ Voer een geldige lengte in.", "danger")
        return redirect(url_for("project_detail", project_id=project.id))

    filament = Filament.query.get_or_404(int(filament_id_str))

    # ✅ Bereken prijs per meter
    prijs_per_meter = 0
    if filament.lengte_per_kg > 0:
        prijs_per_meter = filament.prijs_per_kg / filament.lengte_per_kg

    # ✅ Bereken massa van verbruikte meters
    massa_per_meter_g = 1000 / filament.lengte_per_kg  # gram per meter
    massa_totaal_g = lengte * massa_per_meter_g
    massa_totaal_kg = massa_totaal_g / 1000

    # ✅ Trek af van voorraad (mag in de min gaan)
    if filament.lengte_per_kg > 0:
        totaal_meter = filament.voorraad_kg * filament.lengte_per_kg
        nieuw_meter = totaal_meter - lengte
        filament.voorraad_kg = nieuw_meter / filament.lengte_per_kg

    # ✅ Projectregel toevoegen
    pf = ProjectFilament(
        project_id=project.id,
        filament_id=filament.id,
        lengte_meter=lengte,
        prijs_snapshot=prijs_per_meter
    )
    db.session.add(pf)
    db.session.commit()

    filament_naam = filament.naam
    if filament.kleur:
        filament_naam += f""" <span style="
            display:inline-block;width:15px;height:15px;border-radius:50%;
            border:1px solid #000;background:{filament.kleur};
            vertical-align:middle;margin-left:5px;"></span>"""

    flash(Markup(f"✅ {lengte} meter ({massa_totaal_g:.1f} g) {filament_naam} toegevoegd aan project. Voorraad bijgewerkt."), "success")
    return redirect(url_for("project_detail", project_id=project.id))








@app.route("/project/<int:project_id>/add_resin", methods=["POST"])
def project_add_resin(project_id):
    project = Project.query.get_or_404(project_id)

    resin_id_str = request.form.get("resin_id", "").strip()
    if not resin_id_str.isdigit():
        flash("⚠ Kies eerst een resin en kleur.", "danger")
        return redirect(url_for("project_detail", project_id=project.id))

    gewicht_gram = float(request.form.get("gewicht") or 0)
    if gewicht_gram <= 0:
        flash("⚠ Voer een geldig gewicht in (in gram).", "danger")
        return redirect(url_for("project_detail", project_id=project.id))

    resin = Resin.query.get_or_404(int(resin_id_str))

    # voorraad in kg verminderen
    # voorraad in kg verminderen
    verbruik_kg = gewicht_gram / 1000.0
    resin.voorraad_kg -= verbruik_kg   # geen afknippen meer


    # prijs per gram
    prijs_per_gram = resin.prijs_per_kg / 1000.0

    pr = ProjectResin(
        project_id=project.id,
        resin_id=resin.id,
        gewicht_gram=gewicht_gram,
        prijs_snapshot=prijs_per_gram
    )
    db.session.add(pr)
    db.session.commit()

    resin_naam = resin.naam
    if resin.kleur:
        resin_naam += f""" <span style="
            display:inline-block;width:15px;height:15px;border-radius:50%;
            border:1px solid #000;background:{resin.kleur};
            vertical-align:middle;margin-left:5px;"></span>"""

    flash(Markup(f"✅ {gewicht_gram} gram {resin_naam} toegevoegd aan project."), "success")
    return redirect(url_for("project_detail", project_id=project.id))






    
@app.route("/projects/<int:project_id>/resin/<int:regel_id>/update", methods=["POST"])
def project_update_resin(project_id, regel_id):
    regel = ProjectResin.query.get_or_404(regel_id)
    resin = regel.resin

    oude_gram = regel.gewicht_gram
    nieuwe_gram = float(request.form.get("gram") or 0)

    # verschil berekenen in kg
    verschil_kg = (oude_gram - nieuwe_gram) / 1000.0
    resin.voorraad_kg += verschil_kg

    # prijs per gram berekenen uit prijs per kg
    prijs_per_gram = resin.prijs_per_kg / 1000.0

    regel.gewicht_gram = nieuwe_gram
    regel.prijs_snapshot = prijs_per_gram

    db.session.commit()
    flash("✅ Resinregel bijgewerkt en voorraad aangepast", "success")
    return redirect(url_for("project_detail", project_id=project_id))


@app.route("/projects/<int:project_id>/resin/<int:regel_id>/remove")
def project_remove_resin(project_id, regel_id):
    regel = ProjectResin.query.get_or_404(regel_id)
    resin = regel.resin

    # volledige hoeveelheid terug in voorraad (omzetten naar kg)
    terug_kg = regel.gewicht_gram / 1000.0
    resin.voorraad_kg += terug_kg

    db.session.delete(regel)
    db.session.commit()

    flash("❌ Resinregel verwijderd en voorraad hersteld", "info")
    return redirect(url_for("project_detail", project_id=project_id))

  


# Item regels
@app.route("/project/<int:project_id>/item/<int:regel_id>/update", methods=["POST"])
def project_update_item(project_id, regel_id):
    regel = ProjectItem.query.get_or_404(regel_id)

    oude_hoeveelheid = regel.hoeveelheid
    nieuwe_hoeveelheid = float(request.form["hoeveelheid"])

    # 📉 Voorraad corrigeren
    if regel.item and regel.item.voorraad is not None:
        verschil = nieuwe_hoeveelheid - oude_hoeveelheid
        regel.item.voorraad -= verschil
        if regel.item.voorraad < 0:
            regel.item.voorraad = 0

    regel.hoeveelheid = nieuwe_hoeveelheid
    db.session.commit()

    flash("Item hoeveelheid bijgewerkt en voorraad aangepast.", "success")
    return redirect(url_for("project_detail", project_id=project_id))



@app.route("/project/<int:project_id>/item/<int:regel_id>/delete")
def project_remove_item(project_id, regel_id):
    regel = ProjectItem.query.get_or_404(regel_id)

    # 📈 Voorraad terug aanvullen
    if regel.item and regel.item.voorraad is not None:
        regel.item.voorraad += regel.hoeveelheid

    db.session.delete(regel)
    db.session.commit()
    flash("Item verwijderd en voorraad terug aangepast.", "info")
    return redirect(url_for("project_detail", project_id=project_id))



@app.route("/projects/<int:project_id>/filament/<int:regel_id>/update", methods=["POST"])
def project_update_filament(project_id, regel_id):
    regel = ProjectFilament.query.get_or_404(regel_id)
    filament = regel.filament

    oude_lengte = regel.lengte_meter
    nieuwe_lengte = float(request.form.get("lengte") or 0)

    # bereken massa per meter (in gram)
    massa_per_meter = 1000.0 / (filament.lengte_per_kg or 330)

    # verschil berekenen in gram → omzetten naar kg
    verschil_kg = ((oude_lengte - nieuwe_lengte) * massa_per_meter) / 1000.0
    filament.voorraad_kg += verschil_kg

    # prijs per meter opnieuw vastleggen
    prijs_per_meter = filament.prijs_per_kg / (filament.lengte_per_kg or 330)

    regel.lengte_meter = nieuwe_lengte
    regel.prijs_snapshot = prijs_per_meter

    db.session.commit()
    flash("✅ Filamentregel bijgewerkt en voorraad aangepast", "success")
    return redirect(url_for("project_detail", project_id=project_id))


@app.route("/projects/<int:project_id>/filament/<int:regel_id>/remove")
def project_remove_filament(project_id, regel_id):
    regel = ProjectFilament.query.get_or_404(regel_id)
    filament = regel.filament

    # massa per meter berekenen en alles terugstorten in voorraad
    massa_per_meter = 1000.0 / (filament.lengte_per_kg or 330)
    terug_kg = (regel.lengte_meter * massa_per_meter) / 1000.0
    filament.voorraad_kg += terug_kg

    db.session.delete(regel)
    db.session.commit()

    flash("❌ Filamentregel verwijderd en voorraad hersteld", "info")
    return redirect(url_for("project_detail", project_id=project_id))



# ----- Project: Apparaat toevoegen -----
@app.route("/project/<int:project_id>/add_apparaat", methods=["POST"])
def project_add_apparaat(project_id):
    project = Project.query.get_or_404(project_id)
    apparaat_id = request.form["apparaat_id"]

    # minuten ophalen en omzetten naar uren
    minuten = float(request.form["minuten"])
    uren = minuten / 60.0  

    apparaat = Apparaat.query.get_or_404(apparaat_id)

    # stroomprijs ophalen (laatste waarde of default)
    stroomprijs = Elektriciteit.query.order_by(Elektriciteit.id.desc()).first()
    prijs_snapshot = stroomprijs.prijs_kwh if stroomprijs else 0.30

    regel = ProjectApparaat(
        project_id=project.id,
        apparaat_id=apparaat.id,
        uren=uren,  # altijd in uren opslaan
        vermogen_snapshot=apparaat.vermogen_watt,
        stroomprijs_snapshot=prijs_snapshot
    )
    db.session.add(regel)
    db.session.commit()

    flash("Apparaat toegevoegd aan project.", "success")
    return redirect(url_for("project_detail", project_id=project.id))



@app.route("/project/<int:project_id>/apparaat/<int:regel_id>/update", methods=["GET", "POST"])
def project_update_apparaat(project_id, regel_id):
    regel = ProjectApparaat.query.get_or_404(regel_id)

    if request.method == "POST":
        # minuten ophalen en omzetten naar uren
        minuten = request.form.get("minuten", type=float)
        if minuten is not None:
            regel.uren = minuten / 60.0  # altijd uren opslaan

        # notities (optioneel)
        regel.notities = request.form.get("notities", "")

        db.session.commit()
        flash("Apparaat in project bijgewerkt!", "success")
        return redirect(url_for("project_detail", project_id=project_id))

    return render_template("project_update_apparaat.html", regel=regel, project_id=project_id)



@app.route("/projects/<int:project_id>/add_werkuren", methods=["POST"])
def project_add_werkuren(project_id):
    pr = Project.query.get_or_404(project_id)
    minuten = float(request.form.get("minuten") or 0)

    if minuten <= 0:
        flash("Voer een geldig aantal minuten in.", "danger")
        return redirect(url_for("project_detail", project_id=project_id))

    # laatste uurtarief ophalen
    uurtarief = WerkUurTarief.query.order_by(WerkUurTarief.id.desc()).first()
    if not uurtarief:
        flash("Geen uurtarief ingesteld. Ga eerst naar instellingen.", "danger")
        return redirect(url_for("project_detail", project_id=project_id))

    regel = ProjectWerkUur(
        project_id=pr.id,
        minuten=minuten,
        uurtarief_snapshot=uurtarief.bedrag_per_uur   # ✅ correct veld
    )
    db.session.add(regel)
    db.session.commit()
    flash("Werkuren toegevoegd.", "success")
    return redirect(url_for("project_detail", project_id=project_id))

    
@app.route("/projects/<int:project_id>/remove_werkuren/<int:regel_id>")
def project_remove_werkuren(project_id, regel_id):
    regel = ProjectWerkUur.query.get_or_404(regel_id)

    # check of dit regel bij juiste project hoort
    if regel.project_id != project_id:
        flash("Ongeldige werkurenregel.", "danger")
        return redirect(url_for("project_detail", project_id=project_id))

    db.session.delete(regel)
    db.session.commit()

    flash("Werkurenregel verwijderd.", "success")
    return redirect(url_for("project_detail", project_id=project_id))

@app.route("/projects/<int:project_id>/update_werkuren/<int:regel_id>", methods=["POST"])
def project_update_werkuren(project_id, regel_id):
    regel = ProjectWerkUur.query.get_or_404(regel_id)

    if regel.project_id != project_id:
        flash("Ongeldige werkurenregel.", "danger")
        return redirect(url_for("project_detail", project_id=project_id))

    minuten = float(request.form.get("minuten") or 0)
    if minuten <= 0:
        flash("Voer een geldig aantal minuten in.", "danger")
        return redirect(url_for("project_detail", project_id=project_id))

    regel.minuten = minuten
    db.session.commit()
    flash("Werkurenregel bijgewerkt.", "success")
    return redirect(url_for("project_detail", project_id=project_id))


# ----- Apparaat verwijderen uit een project -----
@app.route("/project/<int:project_id>/apparaat/<int:regel_id>/delete")
def project_remove_apparaat(project_id, regel_id):
    regel = ProjectApparaat.query.get_or_404(regel_id)
    db.session.delete(regel)
    db.session.commit()
    flash("Apparaat uit project verwijderd.", "success")
    return redirect(url_for("project_detail", project_id=project_id))


@app.route("/project/<int:project_id>/add_eenmalig_item", methods=["POST"])
def project_add_eenmalig_item(project_id):
    project = Project.query.get_or_404(project_id)
    naam = request.form.get("naam")
    hoeveelheid = float(request.form.get("hoeveelheid", 1))
    prijs = float(request.form.get("prijs", 0))

    if naam and prijs > 0:
        regel = ProjectEenmaligItem(
            project_id=project.id,
            naam=naam,
            hoeveelheid=hoeveelheid,
            prijs_snapshot=prijs,
        )
        db.session.add(regel)
        db.session.commit()

    return redirect(url_for("project_detail", project_id=project.id))


@app.route("/project/<int:project_id>/remove_eenmalig_item/<int:regel_id>")
def project_remove_eenmalig_item(project_id, regel_id):
    regel = ProjectEenmaligItem.query.get_or_404(regel_id)
    db.session.delete(regel)
    db.session.commit()
    return redirect(url_for("project_detail", project_id=project_id))

@app.route("/project/<int:project_id>/update_eenmalig_item/<int:regel_id>", methods=["POST"])
def project_update_eenmalig_item(project_id, regel_id):
    regel = ProjectEenmaligItem.query.get_or_404(regel_id)
    hoeveelheid = float(request.form.get("hoeveelheid", regel.hoeveelheid))
    prijs = float(request.form.get("prijs", regel.prijs_snapshot))

    regel.hoeveelheid = hoeveelheid
    regel.prijs_snapshot = prijs

    db.session.commit()
    return redirect(url_for("project_detail", project_id=project_id))

@app.route("/projects/<int:project_id>/klant", methods=["GET", "POST"])
def project_klant(project_id):
    project = Project.query.get_or_404(project_id)

    if request.method == "POST":
        naam = request.form.get("naam")
        adres = request.form.get("adres")
        telefoon = request.form.get("telefoon")
        email = request.form.get("email")
        btw = request.form.get("btw")

        if project.klant:  
            # update bestaande klant
            project.klant.naam = naam
            project.klant.adres = adres
            project.klant.telefoon = telefoon
            project.klant.email = email
            project.klant.btw = btw
        else:
            # nieuwe klant koppelen
            klant = ProjectKlant(
                naam=naam,
                adres=adres,
                telefoon=telefoon,
                email=email,
                btw=btw,
                project=project
            )
            db.session.add(klant)

        db.session.commit()
        flash("Klantgegevens opgeslagen!", "success")
        return redirect(url_for("project_detail", project_id=project.id))

    return render_template("project_klant.html", project=project)






# ---------- Helpers voor cascade filtering ----------
from sqlalchemy import func

def _norm(v: str | None):
    """Zet 'null', '', 'None', 'undefined' => None; trimt verder alles."""
    if v is None:
        return None
    s = str(v).strip()
    if s.lower() in ("", "null", "none", "undefined"):
        return None
    return s

def _apply_equal_or_skip(q, column, value):
    """
    - None  => veld is leeg of overgeslagen → GEEN filter (cascade gaat verder).
    - "null" (string) => expliciet geforceerd op kolom IS NULL.
    - anders => kolom == value
    """
    if value is None:  # niks gekozen of niet van toepassing → overslaan
        return q
    if isinstance(value, str) and value.lower() == "null":  # expliciet "null"
        return q.filter(column.is_(None))
    return q.filter(column == value)



def _items_filtered(artikel, modelnummer, type_, waarde, spanning):
    artikel = _norm(artikel)
    modelnummer = _norm(modelnummer)
    type_ = _norm(type_)
    waarde = _norm(waarde)
    spanning = _norm(spanning)

    q = Item.query
    q = _apply_equal_or_skip(q, Item.artikel, artikel)
    q = _apply_equal_or_skip(q, Item.modelnummer, modelnummer)
    q = _apply_equal_or_skip(q, Item.type, type_)
    q = _apply_equal_or_skip(q, Item.waarde, waarde)
    q = _apply_equal_or_skip(q, Item.spanning, spanning)
    return q



    
    
# --- API endpoints voor dynamische item selectie ---


@app.route("/api/get_modelnummers/<artikel>")
def api_get_modelnummers(artikel):
    artikel = _norm(artikel)
    q = Item.query.filter(Item.artikel == artikel)
    vals = [row[0] for row in q.with_entities(Item.modelnummer).distinct().all()]
    # Representatie: None => "null" zodat frontend dit kan doorgeven
    vals = sorted([(v if v is not None else "null") for v in vals], key=lambda x: (x or "").lower())
    return jsonify(vals)

@app.route("/api/get_types/<artikel>/<modelnummer>")
def api_get_types(artikel, modelnummer):
    artikel = _norm(artikel)
    modelnummer = _norm(modelnummer)
    q = Item.query.filter(Item.artikel == artikel)
    q = _apply_equal_or_skip(q, Item.modelnummer, modelnummer)   # hier aangepast
    vals = [row[0] for row in q.with_entities(Item.type).distinct().all()]
    vals = sorted([(v if v is not None else "null") for v in vals], key=lambda x: (x or "").lower())
    return jsonify(vals)


@app.route("/api/get_waardes/<artikel>/<modelnummer>/<type_>")
def api_get_waardes(artikel, modelnummer, type_):
    artikel = _norm(artikel); modelnummer = _norm(modelnummer); type_ = _norm(type_)
    q = Item.query.filter(Item.artikel == artikel)
    q = _apply_equal_or_skip(q, Item.modelnummer, modelnummer)   # hier aangepast
    q = _apply_equal_or_skip(q, Item.type, type_)                # hier aangepast
    vals = [row[0] for row in q.with_entities(Item.waarde).distinct().all()]
    vals = sorted([(v if v is not None else "null") for v in vals], key=lambda x: (x or "").lower())
    return jsonify(vals)


@app.route("/api/get_spanningen/<artikel>/<modelnummer>/<type_>/<waarde>")
def api_get_spanningen(artikel, modelnummer, type_, waarde):
    artikel=_norm(artikel); modelnummer=_norm(modelnummer); type_=_norm(type_); waarde=_norm(waarde)
    q = Item.query.filter(Item.artikel == artikel)
    q = _apply_equal_or_skip(q, Item.modelnummer, modelnummer)   # hier aangepast
    q = _apply_equal_or_skip(q, Item.type, type_)                # hier aangepast
    q = _apply_equal_or_skip(q, Item.waarde, waarde)             # hier aangepast
    vals = [row[0] for row in q.with_entities(Item.spanning).distinct().all()]
    vals = sorted([(v if v is not None else "null") for v in vals], key=lambda x: (x or "").lower())
    return jsonify(vals)


@app.route("/api/get_kleuren/<artikel>/<modelnummer>/<type_>/<waarde>/<spanning>")
def api_get_kleuren(artikel, modelnummer, type_, waarde, spanning):
    q = _items_filtered(artikel, modelnummer, type_, waarde, spanning)
    vals = [row[0] for row in q.with_entities(Item.kleur).distinct().all() if row[0]]
    # Alleen echte kleuren die in DB bij deze combinatie bestaan
    vals = sorted(set(vals), key=lambda x: x.lower())
    return jsonify(vals)


# ---------- API: bepaal het definitieve item_id op ALLE velden ----------
@app.route("/api/get_item_id/<artikel>/<modelnummer>/<type_>")
def api_get_item_id(artikel, modelnummer, type_):
    waarde   = _norm(request.args.get("waarde"))
    spanning = _norm(request.args.get("spanning"))
    kleur    = _norm(request.args.get("kleur"))

    # basisfilter (artikel, modelnummer, type, waarde, spanning)
    q = _items_filtered(artikel, modelnummer, type_, waarde, spanning)

    # kleur apart (optioneel)
    q = _apply_equal_or_skip(q, Item.kleur, kleur)

    matches = q.all()

    if len(matches) == 1:
        return jsonify({"id": matches[0].id})
    elif len(matches) == 0:
        return jsonify({"id": None, "error": "not_found"})
    else:
        return jsonify({
            "id": None,
            "error": "multiple",
            "candidates": [m.id for m in matches]
        })




# ----- Apparaten verwijderen -----
@app.route("/apparaten/<int:apparaat_id>/delete")
def apparaat_delete(apparaat_id):
    apparaat = Apparaat.query.get_or_404(apparaat_id)
    db.session.delete(apparaat)
    db.session.commit()
    flash("Apparaat verwijderd", "success")
    return redirect(url_for("apparaten_settings"))

    
@app.route("/apparaten/<int:apparaat_id>/edit", methods=["GET", "POST"])
def apparaat_edit(apparaat_id):
    apparaat = Apparaat.query.get_or_404(apparaat_id)

    if request.method == "POST":
        apparaat.naam = request.form.get("naam")
        apparaat.vermogen_watt = float(request.form.get("vermogen_watt") or 0)
        db.session.commit()
        flash("Apparaat bijgewerkt!", "success")
        return redirect(url_for("apparaten_settings"))

    return render_template("apparaat_form.html", apparaat=apparaat)




# ----- Items -----
# ----- Nieuw item -----
# ----- Nieuw item -----
@app.route("/items/new", methods=["GET", "POST"])
def item_new():
    def normalize(val):
        return val.strip() if val else ""

    if request.method == "POST":
        artikel = request.form.get("artikel_select")
        if artikel == "_new":
            artikel = request.form.get("artikel_new")
        artikel = normalize(artikel)

        if not artikel:
            flash("❌ Artikelnaam is verplicht!", "danger")
            return redirect(request.url)

        modelnummer = request.form.get("modelnummer_select")
        if modelnummer == "_new":
            modelnummer = request.form.get("modelnummer_new")
        modelnummer = normalize(modelnummer)

        type_val = request.form.get("type_select")
        if type_val == "_new":
            type_val = request.form.get("type_new")
        type_val = normalize(type_val)

        waarde = request.form.get("waarde_select")
        if waarde == "_new":
            waarde = request.form.get("waarde_new")
        waarde = normalize(waarde)

        spanning = normalize(request.form.get("spanning"))
        kleur = normalize(request.form.get("kleur"))
        eenheid = normalize(request.form.get("eenheid")) or "st"
        prijs = float(request.form.get("prijs") or 0)
        voorraad = float(request.form.get("voorraad") or 0)
        bestel_url = normalize(request.form.get("bestel_url"))
        notities = normalize(request.form.get("notities"))
        minimum_stock = float(request.form.get("minimum_stock") or 0)

        i = Item(
            artikel=artikel,
            modelnummer=modelnummer,
            type=type_val,
            waarde=waarde,
            spanning=spanning,
            kleur=kleur,
            eenheid=eenheid,
            prijs=prijs,
            voorraad=voorraad,
            bestel_url=bestel_url,
            notities=notities,
            minimum_stock=minimum_stock
        )
        db.session.add(i)
        db.session.commit()

        if request.form.get("bulk_mode"):   # ✅ bulkmodus actief
            flash("✅ Nieuw item toegevoegd (bulkmodus actief, velden behouden).", "success")
            artikelen = [row[0] for row in db.session.query(Item.artikel).distinct().order_by(Item.artikel.asc()).all() if row[0]]
            modelnummers = [row[0] for row in db.session.query(Item.modelnummer).distinct().order_by(Item.modelnummer.asc()).all() if row[0]]
            types = [row[0] for row in db.session.query(Item.type).distinct().order_by(Item.type.asc()).all() if row[0]]
            waarden = [row[0] for row in db.session.query(Item.waarde).distinct().order_by(Item.waarde.asc()).all() if row[0]]

            return render_template("item_form.html",
                                   item=None,
                                   artikelen=artikelen,
                                   modelnummers=modelnummers,
                                   types=types,
                                   waarden=waarden,
                                   bulk_mode=True,
                                   bulk_defaults=dict(
                                       artikel=artikel,
                                       modelnummer=modelnummer,
                                       type=type_val,
                                       waarde=waarde,
                                       spanning=spanning,
                                       kleur=kleur,
                                       eenheid=eenheid,
                                       prijs=prijs,
                                       voorraad=voorraad,
                                       bestel_url=bestel_url,
                                       notities=notities,
                                       minimum_stock=minimum_stock
                                   ))

        flash("✅ Nieuw item toegevoegd", "success")
        return redirect(url_for("items_settings"))

    artikelen = [row[0] for row in db.session.query(Item.artikel).distinct().order_by(Item.artikel.asc()).all() if row[0]]
    modelnummers = [row[0] for row in db.session.query(Item.modelnummer).distinct().order_by(Item.modelnummer.asc()).all() if row[0]]
    types = [row[0] for row in db.session.query(Item.type).distinct().order_by(Item.type.asc()).all() if row[0]]
    waarden = [row[0] for row in db.session.query(Item.waarde).distinct().order_by(Item.waarde.asc()).all() if row[0]]

    return render_template("item_form.html",
                           item=None,
                           artikelen=artikelen,
                           modelnummers=modelnummers,
                           types=types,
                           waarden=waarden,
                           bulk_mode=False,
                           bulk_defaults=None)





@app.route("/items/<int:item_id>/edit", methods=["GET", "POST"])
def item_edit(item_id):
    def normalize(val):
        return val.strip() if val else ""   # ✅ altijd string

    item = Item.query.get_or_404(item_id)

    if request.method == "POST":
        # --- Artikel ---
        artikel = request.form.get("artikel_select")
        if artikel == "_new":
            artikel = request.form.get("artikel_new")
        artikel = normalize(artikel)

        if not artikel:
            flash("❌ Artikelnaam is verplicht!", "danger")
            return redirect(request.url)

        # --- Modelnummer ---
        modelnummer = request.form.get("modelnummer_select")
        if modelnummer == "_new":
            modelnummer = request.form.get("modelnummer_new")
        modelnummer = normalize(modelnummer)

        # --- Type ---
        type_val = request.form.get("type_select")
        if type_val == "_new":
            type_val = request.form.get("type_new")
        type_val = normalize(type_val)
        
        
        item.voorraad = float(request.form.get("voorraad") or 0)
        if item.voorraad > item.minimum_stock:
            item.besteld = False

        # --- Waarde ---
        waarde = request.form.get("waarde_select")
        if waarde == "_new":
            waarde = request.form.get("waarde_new")
        waarde = normalize(waarde)

        spanning = normalize(request.form.get("spanning"))
        kleur = normalize(request.form.get("kleur"))
        eenheid = normalize(request.form.get("eenheid")) or "st"
        prijs = float(request.form.get("prijs") or 0)

        # --- Duplicate check (exclusief huidig item) ---
        duplicate = Item.query.filter_by(
            artikel=artikel,
            modelnummer=modelnummer,
            type=type_val,
            waarde=waarde,
            spanning=spanning,
            kleur=kleur,
            eenheid=eenheid,
            prijs=prijs
        ).filter(Item.id != item.id).first()

        if duplicate:
            flash("❌ Er bestaat al een ander item met exact dezelfde eigenschappen.", "danger")
            return redirect(request.url)

        # --- Update ---
        item.artikel = artikel
        item.modelnummer = modelnummer
        item.type = type_val
        item.waarde = waarde
        item.spanning = spanning
        item.kleur = kleur
        item.naam = normalize(request.form.get("naam"))
        item.categorie = normalize(request.form.get("categorie"))
        item.eenheid = eenheid
        item.prijs = prijs
        item.voorraad = float(request.form.get("voorraad") or 0)
        item.bestel_url = normalize(request.form.get("bestel_url"))
        item.notities = normalize(request.form.get("notities"))
        item.minimum_stock = float(request.form.get("minimum_stock") or 0)

        db.session.commit()
        flash("✅ Item bijgewerkt!", "success")
        return redirect(url_for("items_settings"))

    artikelen = [row[0] for row in db.session.query(Item.artikel).distinct().order_by(Item.artikel.asc()).all() if row[0]]
    modelnummers = [row[0] for row in db.session.query(Item.modelnummer).distinct().order_by(Item.modelnummer.asc()).all() if row[0]]
    types = [row[0] for row in db.session.query(Item.type).distinct().order_by(Item.type.asc()).all() if row[0]]
    waarden = [row[0] for row in db.session.query(Item.waarde).distinct().order_by(Item.waarde.asc()).all() if row[0]]

    return render_template("item_form.html",
                           item=item,
                           artikelen=artikelen,
                           modelnummers=modelnummers,
                           types=types,
                           waarden=waarden)











@app.route("/items")
def items_settings():
    items = (
        Item.query
        .order_by(func.lower(Item.artikel).asc())
        .all()
    )
    print([it.artikel for it in items])  # 🔍 Debug
    return render_template("items.html", items=items)





    



@app.route("/filament/<int:filament_id>/edit", methods=["GET", "POST"])
def filament_edit(filament_id):
    filament = Filament.query.get_or_404(filament_id)
    if request.method == "POST":
        filament.naam = request.form["naam"]
        filament.prijs_per_kg = float(request.form["prijs_per_kg"])
        filament.lengte_per_kg = float(request.form["lengte_per_kg"])
        filament.voorraad_kg = float(request.form["voorraad_kg"])
        filament.minimum_stock = float(request.form["minimum_stock"])
        filament.kleur = request.form.get("kleur")  # ✅ kleur opslaan
        db.session.commit()
        flash("Filament bijgewerkt.", "success")
        return redirect(url_for("filament_settings"))

    return render_template("filament_edit.html", filament=filament)


@app.route("/resin/<int:resin_id>/edit", methods=["GET", "POST"])
def resin_edit(resin_id):
    resin = Resin.query.get_or_404(resin_id)
    if request.method == "POST":
        resin.naam = request.form["naam"]
        resin.prijs_per_kg = float(request.form["prijs_per_kg"])
        resin.voorraad_kg = float(request.form["voorraad_kg"])
        resin.minimum_stock_kg = float(request.form["minimum_stock_kg"])  # ✅ juiste veldnaam
        resin.kleur = request.form.get("kleur")
        db.session.commit()
        flash("Resin bijgewerkt!", "success")
        return redirect(url_for("resin_settings"))
    return render_template("resin_edit.html", resin=resin)



@app.route("/api/get_filament_kleuren/<naam>")
def get_filament_kleuren(naam):
    filaments = Filament.query.filter_by(naam=naam).all()
    return jsonify([{"id": f.id, "kleur": f.kleur} for f in filaments])

@app.route("/api/get_resin_kleuren/<naam>")
def get_resin_kleuren(naam):
    resins = Resin.query.filter_by(naam=naam).all()
    return jsonify([{"id": r.id, "kleur": r.kleur} for r in resins])





# ----- Instellingen -----
@app.route("/filament", methods=["GET", "POST"])
def filament_settings():
    if request.method == "POST":
        f = Filament(
            naam=request.form["naam"],
            prijs_per_kg=float(request.form.get("prijs_per_kg") or 0),
            lengte_per_kg=float(request.form.get("lengte_per_kg") or 330),
            voorraad_kg=float(request.form.get("voorraad_kg") or 0),
            minimum_stock=float(request.form.get("minimum_stock") or 0),
            kleur=request.form.get("kleur")
        )
        db.session.add(f)
        db.session.commit()
        flash("Filament toegevoegd", "success")
        return redirect(url_for("filament_settings"))

    filaments = Filament.query.all()
    return render_template("filament.html", filaments=filaments)


@app.route("/resin", methods=["GET", "POST"])
def resin_settings():
    if request.method == "POST":
        r = Resin(
            naam=request.form["naam"],
            prijs_per_kg=float(request.form.get("prijs_per_kg") or 0),
            voorraad_kg=float(request.form.get("voorraad_kg") or 0),
            minimum_stock_kg=float(request.form.get("minimum_stock_kg") or 0),  # ✅ juiste veldnaam
            kleur=request.form.get("kleur")
        )
        db.session.add(r)
        db.session.commit()
        flash("Resin toegevoegd", "success")
        return redirect(url_for("resin_settings"))

    resins = Resin.query.all()
    return render_template("resin.html", resins=resins)



@app.route("/apparaten", methods=["GET", "POST"])
def apparaten_settings():
    if request.method == "POST":
        naam = request.form.get("naam")
        vermogen_watt = float(request.form.get("vermogen_watt", 0))

        nieuw = Apparaat(naam=naam, vermogen_watt=vermogen_watt)
        db.session.add(nieuw)
        db.session.commit()
        flash("Apparaat toegevoegd!", "success")
        return redirect(url_for("apparaten_settings"))

    apparaten = Apparaat.query.all()
    prijs = Elektriciteit.query.first().prijs_kwh if Elektriciteit.query.first() else 0.0
    return render_template("apparaten.html", apparaten=apparaten, prijs=prijs)


@app.route("/elektriciteit", methods=["GET", "POST"])
def elektriciteit_settings():
    settings = Elektriciteit.query.first()
    if request.method == "POST":
        prijs = float(request.form["prijs"])
        if not settings:
            settings = Elektriciteit(prijs_kwh=prijs)
            db.session.add(settings)
        else:
            settings.prijs_kwh = prijs
        db.session.commit()
        return redirect(url_for("elektriciteit_settings"))

    apparaten = Apparaat.query.all()
    prijs = settings.prijs_kwh if settings else 0

    selected_app = None
    minuten = None
    kost = None
    if request.args.get("app_id") and request.args.get("minuten"):
        selected_app = Apparaat.query.get(int(request.args["app_id"]))
        minuten = float(request.args["minuten"])
        kost = (selected_app.vermogen_watt / 1000) * prijs * (minuten / 60)

    return render_template(
        "elektriciteit.html",
        prijs=prijs,
        apparaten=apparaten,
        selected_app=selected_app,
        minuten=minuten,
        kost=kost,
    )



@app.route("/werkuren", methods=["GET", "POST"])
def werkuren_settings():
    # laatste tarief ophalen
    tarief = WerkUurTarief.query.order_by(WerkUurTarief.id.desc()).first()

    if request.method == "POST":
        prijs = float(request.form.get("bedrag_per_uur") or 0)
        nieuw = WerkUurTarief(bedrag_per_uur=prijs)
        db.session.add(nieuw)
        db.session.commit()
        flash("Uurtarief opgeslagen", "success")
        return redirect(url_for("werkuren_settings"))

    return render_template("werkuren_settings.html", tarief=tarief)



# ----- Deletes -----
@app.route("/resin/<int:resin_id>/delete")
def resin_delete(resin_id):
    r = Resin.query.get_or_404(resin_id)
    if r.projectresins:
        flash("Kan resin niet verwijderen omdat het in projecten wordt gebruikt.", "danger")
        return redirect(url_for("resin_settings"))
    db.session.delete(r)
    db.session.commit()
    flash("Resin verwijderd.", "success")
    return redirect(url_for("resin_settings"))


@app.route("/filament/<int:filament_id>/delete")
def filament_delete(filament_id):
    f = Filament.query.get_or_404(filament_id)
    if f.projectfilaments:
        flash("Kan filament niet verwijderen omdat het in projecten wordt gebruikt.", "danger")
        return redirect(url_for("filament_settings"))
    db.session.delete(f)
    db.session.commit()
    flash("Filament verwijderd.", "success")
    return redirect(url_for("filament_settings"))


@app.route("/item/<int:id>/delete")
def item_delete(id):
    i = Item.query.get_or_404(id)
    if i.projectitems:
        flash("Kan item niet verwijderen omdat het in projecten wordt gebruikt.", "danger")
        return redirect(url_for("magazijn"))
    db.session.delete(i)
    db.session.commit()
    flash("Item verwijderd.", "success")
    return redirect(url_for("magazijn"))

# ----- Factuurinstellingen -----

@app.route("/factuur", methods=["GET", "POST"])
def factuur_settings():
    settings = FactuurInstellingen.query.first()
    if not settings:
        settings = FactuurInstellingen()
        db.session.add(settings)
        db.session.commit()

    if request.method == "POST":
        settings.naam = request.form.get("naam")
        settings.adres = request.form.get("adres")
        settings.telefoon = request.form.get("telefoon")
        settings.website = request.form.get("website")
        settings.btw = request.form.get("btw")
        settings.mail = request.form.get("mail")

        # Logo upload
        logo = request.files.get("logo")
        if logo and logo.filename:
            upload_dir = os.path.join("static", "uploads")
            os.makedirs(upload_dir, exist_ok=True)
            path = os.path.join(upload_dir, logo.filename)
            logo.save(path)
            settings.logo_bestand = path

        db.session.commit()
        flash("✅ Factuurinstellingen opgeslagen", "success")
        return redirect(url_for("factuur_settings"))

    return render_template("factuur_settings.html", settings=settings)


@app.route("/factuur/test")
def factuur_test():
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, Image
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.pagesizes import A4
    from reportlab.lib import colors
    from io import BytesIO
    
    
    
    
    buffer = BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4,
                            rightMargin=40, leftMargin=40, topMargin=60, bottomMargin=40)
    styles = getSampleStyleSheet()
    elems = []

    settings = FactuurInstellingen.query.first()

    # --- Header ---
    header_data = []
    if settings.logo_bestand:
        header_data.append([Image(settings.logo_bestand, width=100, height=50),
                            Paragraph(f"<b>{settings.naam or ''}</b><br/>{settings.adres or ''}<br/>"
                                      f"Tel: {settings.telefoon or ''}<br/>{settings.mail or ''}<br/>{settings.website or ''}",
                                      styles["Normal"])])
        header_table = Table(header_data, colWidths=[120, 350])
    else:
        header_data.append([Paragraph(f"<b>{settings.naam or ''}</b><br/>{settings.adres or ''}<br/>"
                                      f"Tel: {settings.telefoon or ''}<br/>{settings.mail or ''}<br/>{settings.website or ''}",
                                      styles["Normal"])])
        header_table = Table(header_data, colWidths=[470])

    header_table.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP")
    ]))
    elems.append(header_table)
    elems.append(Spacer(1, 20))

    # --- Titel factuur ---
    elems.append(Paragraph("<b>FACTUUR</b>", styles["Title"]))
    elems.append(Spacer(1, 12))

    # --- Factuur info blok ---
    factuur_info = Table([
        ["Factuurnummer:", "2025-001"],
        ["Factuurdatum:", datetime.now().strftime("%d-%m-%Y")],
        ["BTW-nummer:", settings.btw or ""],
    ], colWidths=[120, 350])

    factuur_info.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("FONTNAME", (0, 0), (-1, -1), "Helvetica"),
        ("FONTSIZE", (0, 0), (-1, -1), 10),
    ]))

    elems.append(factuur_info)
    elems.append(Spacer(1, 20))

    # --- Voorbeeld factuurlijnen ---
    data = [
        ["Omschrijving", "Aantal", "Prijs/stuk", "Totaal"],
        ["Voorbeeld product A", "2", "€ 25,00", "€ 50,00"],
        ["Voorbeeld product B", "1", "€ 40,00", "€ 40,00"],
    ]
    table = Table(data, colWidths=[250, 70, 70, 80])
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.black),
        ("ALIGN", (1, 1), (-1, -1), "CENTER"),
        ("GRID", (0, 0), (-1, -1), 0.25, colors.grey),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
    ]))
    elems.append(table)
    elems.append(Spacer(1, 20))

    # --- Totaal ---
    total_table = Table([
        ["Subtotaal:", "€ 90,00"],
        ["BTW (21%):", "€ 18,90"],
        ["Totaal:", "€ 108,90"]
    ], colWidths=[400, 100])
    total_table.setStyle(TableStyle([
        ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
        ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
    ]))
    elems.append(total_table)
    elems.append(Spacer(1, 30))

    # --- Footer ---
    elems.append(Paragraph(
        "Gelieve het totaalbedrag over te maken naar IBAN: BE00 1234 5678 9012, "
        "op naam van {0}. Betalingstermijn: 14 dagen.".format(settings.naam or "Bedrijf"),
        ParagraphStyle("footer", fontSize=9, textColor=colors.grey)
    ))

    doc.build(elems)

    pdf = buffer.getvalue()
    buffer.close()

    response = make_response(pdf)
    response.headers["Content-Type"] = "application/pdf"
    response.headers["Content-Disposition"] = "inline; filename=testfactuur.pdf"
    return response


@app.route("/projects/<int:project_id>/factuur")
def project_factuur(project_id):
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, Image
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.pagesizes import A4
    from reportlab.lib import colors

    project = Project.query.get_or_404(project_id)

    include_subs = request.args.get("include_subs") == "1"

    projecten = [project]
    if include_subs:
        subprojecten = Project.query.filter_by(parent_id=project.id).all()
        projecten += subprojecten

    # ✅ helper BINNEN de functie
    def all_from_projects(attr):
        out = []
        for p in projecten:
            out.extend(getattr(p, attr))
        return out

    inst = FactuurInstellingen.query.first()
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        rightMargin=40,
        leftMargin=40,
        topMargin=60,
        bottomMargin=40
    )
    styles = getSampleStyleSheet()
    elems = []


    # --- HEADER ---
    logo_path = os.path.join("static", "logo.png")
    logo_img = Image(logo_path, width=80, height=80) if os.path.exists(logo_path) else ""

    left_text = Paragraph(
        f"<b>{inst.naam}</b><br/>{inst.adres}<br/>Tel: {inst.telefoon}<br/>{inst.mail}<br/>{inst.website}<br/>BTW: {inst.btw}",
        styles["Normal"]
    )
    right_text = Paragraph(
        f"<b>{project.klant.naam or ''}</b><br/>{project.klant.adres or ''}<br/>"
        f"Tel: {project.klant.telefoon or ''}<br/>{project.klant.email or ''}<br/>BTW: {project.klant.btw or ''}",
        styles["Normal"]
    ) if project.klant else Paragraph("", styles["Normal"])

    header_table = Table([[logo_img, ""], [left_text, right_text]], colWidths=[270, 200])
    header_table.setStyle(TableStyle([
        ("VALIGN", (0,0), (-1,-1), "TOP"),
        ("ALIGN", (1,1), (1,1), "RIGHT"),
        ("LEFTPADDING", (0,0), (-1,-1), 0),
        ("RIGHTPADDING", (0,0), (-1,-1), 0),
    ]))
    elems.append(header_table)
    elems.append(Spacer(1, 18))
    
    # Titel + datum
    title_style = styles["Title"]; title_style.alignment = 1
    elems.append(Paragraph("FACTUUR", title_style))
    vandaag = datetime.today().strftime("%d-%m-%Y")
    elems.append(Spacer(1, 6))
    elems.append(Paragraph(f"<b>Factuurdatum:</b> {vandaag}", styles["Normal"]))
    elems.append(Spacer(1, 18))

    # --- Helper ---
    def make_table(title, rows, headers, col_widths, subtotal=None, extra_info=None):
        if not rows and not extra_info:
            return []
        elems = [Paragraph(f"<b>{title}</b>", styles["Heading4"])]

        if rows:
            data = [headers] + rows
            table = Table(data, colWidths=col_widths)
            table.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
                ("BOX", (0, 0), (-1, -1), 0.25, colors.black),
                ("INNERGRID", (0, 0), (-1, -1), 0.25, colors.black),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("ALIGN", (1, 1), (-1, -1), "RIGHT"),
            ]))
            elems.append(table)

        if extra_info:
            extra_table = Table([[extra_info, ""]], colWidths=[sum(col_widths[:-1]), col_widths[-1]])
            extra_table.setStyle(TableStyle([
                ("BOX", (0, 0), (-1, -1), 0.25, colors.black),
                ("FONTNAME", (0, 0), (-1, -1), "Helvetica-Bold"),
                ("ALIGN", (0, 0), (0, 0), "RIGHT"),
                ("ALIGN", (1, 0), (1, 0), "RIGHT"),
            ]))
            elems.append(extra_table)

        if subtotal is not None:
            subtotal_table = Table([["Subtotaal:", f"€ {subtotal:.2f}"]],
                                   colWidths=[sum(col_widths[:-1]), col_widths[-1]])
            subtotal_table.setStyle(TableStyle([
                ("BOX", (0, 0), (-1, -1), 0.25, colors.black),
                ("FONTNAME", (0, 0), (-1, -1), "Helvetica-Bold"),
                ("ALIGN", (0, 0), (-1, -1), "RIGHT"),
            ]))
            elems.append(subtotal_table)

        elems.append(Spacer(1, 12))
        return elems

    def merge_rows(rows, name_index, qty_index, price_index=None, keep_cols=None,
                   *, hide_qty=False, qty_suffix=None):
        merged = {}
        for row in rows:
            name = str(row[name_index]).strip()
            qty = parse_qty(row[qty_index])

            cost = 0.0
            if price_index is not None and price_index < len(row):
                try:
                    cost = float(str(row[price_index]).replace("€", "").replace(",", ".").strip())
                except ValueError:
                    cost = 0.0

            if name not in merged:
                merged[name] = {
                    "qty": 0.0,
                    "cost": 0.0,
                    "keep": [row[i] for i in keep_cols] if keep_cols else []
                }

            merged[name]["qty"] += qty
            merged[name]["cost"] += cost

        new_rows = []
        for name, data in merged.items():
            qty_str  = f"{data['qty']:.2f}"
            cost_str = f"€ {data['cost']:.2f}"

            if keep_cols:
                if hide_qty:
                    rendered_name = f"{int(round(data['qty']))}{qty_suffix or ''}" if qty_suffix else name
                    new_rows.append([rendered_name] + data["keep"] + [cost_str])
                else:
                    new_rows.append([name, qty_str] + data["keep"] + [cost_str])
            else:
                if hide_qty:
                    rendered_name = f"{int(round(data['qty']))}{qty_suffix or ''}" if qty_suffix else name
                    new_rows.append([rendered_name, cost_str])
                else:
                    new_rows.append([name, qty_str, cost_str])

        return new_rows

    # --- Secties ---
    # Materialen
    regels = all_from_projects("regels")

    rows = [[
        " - ".join(filter(None, [
            r.item.artikel,
            r.item.modelnummer,
            r.item.type,
            r.item.waarde
        ])),
        f"{r.hoeveelheid:g}",
        f"€ {r.prijs_snapshot:.2f}",
        f"€ {(r.hoeveelheid * r.prijs_snapshot):.2f}"
    ] for r in regels]

    if rows:
        rows = merge_rows(rows, 0, 1, 3, keep_cols=[2])
        subtotal = sum(r.hoeveelheid * r.prijs_snapshot for r in regels)
        elems += make_table(
            "Materialen",
            rows,
            ["Artikel", "Aantal", "Prijs", "Totaal"],
            [200, 70, 80, 80],
            subtotal=subtotal
        )




    # Eenmalige items
    eenmalige = all_from_projects("eenmalige_items")

    rows = [[
        e.naam,
        f"{e.hoeveelheid:g}",
        f"€ {e.prijs_snapshot:.2f}",
        f"€ {(e.hoeveelheid * e.prijs_snapshot):.2f}"
    ] for e in eenmalige]

    if rows:
        rows = merge_rows(rows, 0, 1, 3, keep_cols=[2])
        subtotal = sum(e.hoeveelheid * e.prijs_snapshot for e in eenmalige)
        elems += make_table(
            "Eenmalige items",
            rows,
            ["Naam", "Aantal", "Prijs/stuk", "Totaal"],
            [200, 70, 80, 80],
            subtotal=subtotal
        )



    # Filament
    filament = all_from_projects("filament_regels")

    rows = [[
        f.filament.naam,
        f"{f.lengte_meter:.2f} m",
        f"€ {f.prijs_snapshot:.4f}/m",
        f"€ {(f.lengte_meter * f.prijs_snapshot):.2f}"
    ] for f in filament]

    if rows:
        rows = merge_rows(rows, 0, 1, 3, keep_cols=[2])
        subtotal = sum(f.lengte_meter * f.prijs_snapshot for f in filament)
        totaal_m = sum(f.lengte_meter for f in filament)
        totaal_kg = totaal_m * 0.003

        elems += make_table(
            "Filament",
            rows,
            ["Naam", "Lengte", "Prijs/m", "Totaal"],
            [200, 70, 80, 80],
            subtotal=subtotal,
            extra_info=f"Totaal gebruikt: {totaal_m:.2f} m ({totaal_kg:.3f} kg)"
        )



    # Resin
    resin = all_from_projects("resin_regels")

    rows = [[
        r.resin.naam,
        f"{r.gewicht_gram:.0f} g",
        f"€ {r.prijs_snapshot:.4f}/g",
        f"€ {(r.gewicht_gram * r.prijs_snapshot):.2f}"
    ] for r in resin]

    if rows:
        rows = merge_rows(rows, 0, 1, 3, keep_cols=[2])
        subtotal = sum(r.gewicht_gram * r.prijs_snapshot for r in resin)
        totaal_g = sum(r.gewicht_gram for r in resin)
        totaal_kg = totaal_g / 1000

        elems += make_table(
            "Resin",
            rows,
            ["Naam", "Gewicht", "Prijs/g", "Totaal"],
            [200, 70, 80, 80],
            subtotal=subtotal,
            extra_info=f"Totaal gebruikt: {totaal_g:.0f} g ({totaal_kg:.3f} kg)"
        )


    
    # probeer eerst de snapshot; zo niet, val terug op je globale elektriciteitsinstelling
    def prijs_per_kwh(a):
        if a.stroomprijs_snapshot and a.stroomprijs_snapshot > 0:
            return float(a.stroomprijs_snapshot)
        s = ElektriciteitInstelling.query.first()
        return float(s.prijs_per_kwh) if s and s.prijs_per_kwh else 0.0
    
    
    # Apparaten
    apparaten = all_from_projects("apparaat_regels")

    rows = []
    for a in apparaten:
        kwh = prijs_per_kwh(a)
        kw = (a.vermogen_snapshot or 0) / 1000
        tarief = kw * kwh
        totaal = tarief * (a.uren or 0)

        rows.append([
            a.apparaat.naam,
            f"{a.uren:.2f} u",
            f"{a.vermogen_snapshot:.1f} W",
            f"€ {tarief:.4f}/u",
            f"€ {totaal:.2f}"
        ])

    if rows:
        rows = merge_rows(rows, 0, 1, 4, keep_cols=[2, 3])
        subtotal = sum(
            ((a.vermogen_snapshot or 0)/1000) * prijs_per_kwh(a) * (a.uren or 0)
            for a in apparaten
        )

        totaal_min = sum(int((a.uren or 0) * 60) for a in apparaten)
        d, r = divmod(totaal_min, 1440)
        u, m = divmod(r, 60)

        elems += make_table(
            "Apparaatgebruik",
            rows,
            ["Naam", "Tijd", "Vermogen", "Tarief", "Totaal"],
            [150, 60, 60, 80, 80],
            subtotal=subtotal,
            extra_info=f"Totale tijd: {d}d {u}u {m}m"
        )





    # Werkuren
    werkuren = all_from_projects("werkuren_regels")

    rows = [[
        f"{w.minuten:.0f} min",
        f"€ {w.uurtarief_snapshot:.2f}/u",
        f"€ {w.uurtarief_snapshot/60:.4f}/min",
        f"€ {(w.minuten/60) * w.uurtarief_snapshot:.2f}"
    ] for w in werkuren]

    if rows:
        rows = merge_rows(rows, 0, 0, 3, keep_cols=[1, 2], hide_qty=True, qty_suffix=" min")
        subtotal = sum((w.minuten/60) * w.uurtarief_snapshot for w in werkuren)

        totaal_min = sum(w.minuten for w in werkuren)
        d, r = divmod(totaal_min, 1440)
        u, m = divmod(r, 60)

        elems += make_table(
            "Werkuren",
            rows,
            ["Tijd", "Tarief/uur", "Tarief/min", "Totaal"],
            [200, 70, 80, 80],
            subtotal=subtotal,
            extra_info=f"Totaal gewerkt: {d}d {u}u {m}m"
        )



    # --- Totaal ---
    subtotaal = (
        sum(r.hoeveelheid * r.prijs_snapshot for r in all_from_projects("regels")) +
        sum(e.hoeveelheid * e.prijs_snapshot for e in all_from_projects("eenmalige_items")) +
        sum(f.lengte_meter * f.prijs_snapshot for f in all_from_projects("filament_regels")) +
        sum(r.gewicht_gram * r.prijs_snapshot for r in all_from_projects("resin_regels")) +
        sum((a.vermogen_snapshot/1000) * prijs_per_kwh(a) * (a.uren or 0) for a in all_from_projects("apparaat_regels")) +
        sum((w.minuten/60) * w.uurtarief_snapshot for w in all_from_projects("werkuren_regels"))
    )

    korting = project.korting if getattr(project, "korting_enabled", False) else 0.0
    btw_percentage = project.btw_percentage if project.btw_enabled else 0.0
    totaal_na_korting = max(subtotaal - korting, 0)
    btw_bedrag = totaal_na_korting * (btw_percentage/100) if project.btw_enabled else 0
    totaal_incl_btw = totaal_na_korting + btw_bedrag

    total_rows = [["Subtotaal:", f"€ {subtotaal:.2f}"]]

    if getattr(project, "korting_enabled", False) and korting > 0:
        total_rows.append(["Korting:", f"- € {korting:.2f}"])
        total_rows.append(["Totaal excl. BTW:", f"€ {totaal_na_korting:.2f}"])
    else:
        totaal_na_korting = subtotaal

    if project.btw_enabled and btw_percentage > 0:
        total_rows.append([f"BTW ({btw_percentage:.0f}%):", f"€ {btw_bedrag:.2f}"])
        total_rows.append(["Totaal incl. BTW:", f"€ {totaal_incl_btw:.2f}"])
    else:
        total_rows.append(["Totaal:", f"€ {totaal_incl_btw:.2f}"])

    total_table = Table(total_rows, colWidths=[350,100])
    total_table.setStyle(TableStyle([
        ("ALIGN",(1,0),(-1,-1),"RIGHT"),
        ("FONTNAME",(0,0),(-1,-1),"Helvetica-Bold"),
        ("FONTSIZE",(0,0),(-1,-1),11),
    ]))
    elems.append(total_table)

    # Build PDF
    doc.build(elems)
    pdf = buffer.getvalue(); buffer.close()
    filename = f"Factuur_{project.naam.replace(' ','_')}.pdf"
    return send_file(io.BytesIO(pdf), mimetype="application/pdf", download_name=filename, as_attachment=True)












@app.route("/item/<int:item_id>/undo_besteld", methods=["POST"])
def undo_besteld(item_id):
    item = Item.query.get_or_404(item_id)
    item.besteld = False
    db.session.commit()
    flash(f"{item.artikel} terug verwijderd uit besteld-lijst.", "info")
    return redirect(url_for("dashboard"))


@app.route("/projects/<int:project_id>/set_discount", methods=["POST"])
def set_discount(project_id):
    project = Project.query.get_or_404(project_id)

    try:
        korting = float(request.form.get("korting", 0)) or 0.0
    except ValueError:
        korting = 0.0

    try:
        btw_percentage = float(request.form.get("btw_percentage", 21)) or 21.0
    except ValueError:
        btw_percentage = 21.0

    # Checkbox uitlezen (alleen aanwezig in POST als aangevinkt)
    btw_enabled = "btw_enabled" in request.form

    project.korting = korting
    project.btw_percentage = btw_percentage
    project.btw_enabled = btw_enabled

    db.session.commit()
    flash(
        f"Korting: € {korting:.2f}, "
        f"BTW: {'uitgeschakeld' if not btw_enabled else str(btw_percentage) + '%'}",
        "success"
    )
    return redirect(url_for("project_detail", project_id=project.id))

@app.route("/projects/<int:project_id>/set_pricing", methods=["POST"])
def set_pricing(project_id):
    project = Project.query.get_or_404(project_id)

    # Opslaan van korting en BTW instellingen
    project.korting = float(request.form.get("korting") or 0)
    project.korting_enabled = "korting_enabled" in request.form  # ✅ toegevoegd

    project.btw_percentage = float(request.form.get("btw_percentage") or 21)
    project.btw_enabled = "btw_enabled" in request.form

    db.session.commit()
    flash("Prijsinstellingen opgeslagen.", "success")
    return redirect(url_for("project_detail", project_id=project.id))




@app.route("/projects/<int:project_id>/offerte")
def project_offerte(project_id):
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, Image
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.pagesizes import A4
    from reportlab.lib import colors

    project = Project.query.get_or_404(project_id)

    include_subs = request.args.get("include_subs") == "1"

    projecten = [project]
    if include_subs:
        subprojecten = Project.query.filter_by(parent_id=project.id).all()
        projecten += subprojecten

    # ✅ helper BINNEN de functie
    def all_from_projects(attr):
        out = []
        for p in projecten:
            out.extend(getattr(p, attr))
        return out

    inst = FactuurInstellingen.query.first()
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        rightMargin=40,
        leftMargin=40,
        topMargin=60,
        bottomMargin=40
    )
    styles = getSampleStyleSheet()
    elems = []


    # --- HEADER ---
    logo_path = os.path.join("static", "logo.png")
    logo_img = Image(logo_path, width=80, height=80) if os.path.exists(logo_path) else ""

    left_text = Paragraph(
        f"<b>{inst.naam}</b><br/>{inst.adres}<br/>Tel: {inst.telefoon}<br/>{inst.mail}<br/>{inst.website}<br/>BTW: {inst.btw}",
        styles["Normal"]
    )
    right_text = Paragraph(
        f"<b>{project.klant.naam or ''}</b><br/>{project.klant.adres or ''}<br/>"
        f"Tel: {project.klant.telefoon or ''}<br/>{project.klant.email or ''}<br/>BTW: {project.klant.btw or ''}",
        styles["Normal"]
    ) if project.klant else Paragraph("", styles["Normal"])

    header_table = Table([[logo_img, ""], [left_text, right_text]], colWidths=[270, 200])
    header_table.setStyle(TableStyle([
        ("VALIGN", (0,0), (-1,-1), "TOP"),
        ("ALIGN", (1,1), (1,1), "RIGHT"),
        ("LEFTPADDING", (0,0), (-1,-1), 0),
        ("RIGHTPADDING", (0,0), (-1,-1), 0),
    ]))
    elems.append(header_table)
    elems.append(Spacer(1, 18))
    
    # Titel + datum
    title_style = styles["Title"]; title_style.alignment = 1
    elems.append(Paragraph("FACTUUR", title_style))
    vandaag = datetime.today().strftime("%d-%m-%Y")
    elems.append(Spacer(1, 6))
    elems.append(Paragraph(f"<b>Factuurdatum:</b> {vandaag}", styles["Normal"]))
    elems.append(Spacer(1, 18))

    # --- Helper ---
    def make_table(title, rows, headers, col_widths, subtotal=None, extra_info=None):
        if not rows and not extra_info:
            return []
        elems = [Paragraph(f"<b>{title}</b>", styles["Heading4"])]

        if rows:
            data = [headers] + rows
            table = Table(data, colWidths=col_widths)
            table.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
                ("BOX", (0, 0), (-1, -1), 0.25, colors.black),
                ("INNERGRID", (0, 0), (-1, -1), 0.25, colors.black),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("ALIGN", (1, 1), (-1, -1), "RIGHT"),
            ]))
            elems.append(table)

        if extra_info:
            extra_table = Table([[extra_info, ""]], colWidths=[sum(col_widths[:-1]), col_widths[-1]])
            extra_table.setStyle(TableStyle([
                ("BOX", (0, 0), (-1, -1), 0.25, colors.black),
                ("FONTNAME", (0, 0), (-1, -1), "Helvetica-Bold"),
                ("ALIGN", (0, 0), (0, 0), "RIGHT"),
                ("ALIGN", (1, 0), (1, 0), "RIGHT"),
            ]))
            elems.append(extra_table)

        if subtotal is not None:
            subtotal_table = Table([["Subtotaal:", f"€ {subtotal:.2f}"]],
                                   colWidths=[sum(col_widths[:-1]), col_widths[-1]])
            subtotal_table.setStyle(TableStyle([
                ("BOX", (0, 0), (-1, -1), 0.25, colors.black),
                ("FONTNAME", (0, 0), (-1, -1), "Helvetica-Bold"),
                ("ALIGN", (0, 0), (-1, -1), "RIGHT"),
            ]))
            elems.append(subtotal_table)

        elems.append(Spacer(1, 12))
        return elems

    def merge_rows(rows, name_index, qty_index, price_index=None, keep_cols=None,
                   *, hide_qty=False, qty_suffix=None):
        merged = {}
        for row in rows:
            name = str(row[name_index]).strip()
            qty = parse_qty(row[qty_index])

            cost = 0.0
            if price_index is not None and price_index < len(row):
                try:
                    cost = float(str(row[price_index]).replace("€", "").replace(",", ".").strip())
                except ValueError:
                    cost = 0.0

            if name not in merged:
                merged[name] = {
                    "qty": 0.0,
                    "cost": 0.0,
                    "keep": [row[i] for i in keep_cols] if keep_cols else []
                }

            merged[name]["qty"] += qty
            merged[name]["cost"] += cost

        new_rows = []
        for name, data in merged.items():
            qty_str  = f"{data['qty']:.2f}"
            cost_str = f"€ {data['cost']:.2f}"

            if keep_cols:
                if hide_qty:
                    rendered_name = f"{int(round(data['qty']))}{qty_suffix or ''}" if qty_suffix else name
                    new_rows.append([rendered_name] + data["keep"] + [cost_str])
                else:
                    new_rows.append([name, qty_str] + data["keep"] + [cost_str])
            else:
                if hide_qty:
                    rendered_name = f"{int(round(data['qty']))}{qty_suffix or ''}" if qty_suffix else name
                    new_rows.append([rendered_name, cost_str])
                else:
                    new_rows.append([name, qty_str, cost_str])

        return new_rows

    # --- Secties ---
    # Materialen
    regels = all_from_projects("regels")

    rows = [[
        " - ".join(filter(None, [
            r.item.artikel,
            r.item.modelnummer,
            r.item.type,
            r.item.waarde
        ])),
        f"{r.hoeveelheid:g}",
        f"€ {r.prijs_snapshot:.2f}",
        f"€ {(r.hoeveelheid * r.prijs_snapshot):.2f}"
    ] for r in regels]

    if rows:
        rows = merge_rows(rows, 0, 1, 3, keep_cols=[2])
        subtotal = sum(r.hoeveelheid * r.prijs_snapshot for r in regels)
        elems += make_table(
            "Materialen",
            rows,
            ["Artikel", "Aantal", "Prijs", "Totaal"],
            [200, 70, 80, 80],
            subtotal=subtotal
        )




    # Eenmalige items
    eenmalige = all_from_projects("eenmalige_items")

    rows = [[
        e.naam,
        f"{e.hoeveelheid:g}",
        f"€ {e.prijs_snapshot:.2f}",
        f"€ {(e.hoeveelheid * e.prijs_snapshot):.2f}"
    ] for e in eenmalige]

    if rows:
        rows = merge_rows(rows, 0, 1, 3, keep_cols=[2])
        subtotal = sum(e.hoeveelheid * e.prijs_snapshot for e in eenmalige)
        elems += make_table(
            "Eenmalige items",
            rows,
            ["Naam", "Aantal", "Prijs/stuk", "Totaal"],
            [200, 70, 80, 80],
            subtotal=subtotal
        )



    # Filament
    filament = all_from_projects("filament_regels")

    rows = [[
        f.filament.naam,
        f"{f.lengte_meter:.2f} m",
        f"€ {f.prijs_snapshot:.4f}/m",
        f"€ {(f.lengte_meter * f.prijs_snapshot):.2f}"
    ] for f in filament]

    if rows:
        rows = merge_rows(rows, 0, 1, 3, keep_cols=[2])
        subtotal = sum(f.lengte_meter * f.prijs_snapshot for f in filament)
        totaal_m = sum(f.lengte_meter for f in filament)
        totaal_kg = totaal_m * 0.003

        elems += make_table(
            "Filament",
            rows,
            ["Naam", "Lengte", "Prijs/m", "Totaal"],
            [200, 70, 80, 80],
            subtotal=subtotal,
            extra_info=f"Totaal gebruikt: {totaal_m:.2f} m ({totaal_kg:.3f} kg)"
        )



    # Resin
    resin = all_from_projects("resin_regels")

    rows = [[
        r.resin.naam,
        f"{r.gewicht_gram:.0f} g",
        f"€ {r.prijs_snapshot:.4f}/g",
        f"€ {(r.gewicht_gram * r.prijs_snapshot):.2f}"
    ] for r in resin]

    if rows:
        rows = merge_rows(rows, 0, 1, 3, keep_cols=[2])
        subtotal = sum(r.gewicht_gram * r.prijs_snapshot for r in resin)
        totaal_g = sum(r.gewicht_gram for r in resin)
        totaal_kg = totaal_g / 1000

        elems += make_table(
            "Resin",
            rows,
            ["Naam", "Gewicht", "Prijs/g", "Totaal"],
            [200, 70, 80, 80],
            subtotal=subtotal,
            extra_info=f"Totaal gebruikt: {totaal_g:.0f} g ({totaal_kg:.3f} kg)"
        )


    
    # probeer eerst de snapshot; zo niet, val terug op je globale elektriciteitsinstelling
    def prijs_per_kwh(a):
        if a.stroomprijs_snapshot and a.stroomprijs_snapshot > 0:
            return float(a.stroomprijs_snapshot)
        s = ElektriciteitInstelling.query.first()
        return float(s.prijs_per_kwh) if s and s.prijs_per_kwh else 0.0
    
    
    # Apparaten
    apparaten = all_from_projects("apparaat_regels")

    rows = []
    for a in apparaten:
        kwh = prijs_per_kwh(a)
        kw = (a.vermogen_snapshot or 0) / 1000
        tarief = kw * kwh
        totaal = tarief * (a.uren or 0)

        rows.append([
            a.apparaat.naam,
            f"{a.uren:.2f} u",
            f"{a.vermogen_snapshot:.1f} W",
            f"€ {tarief:.4f}/u",
            f"€ {totaal:.2f}"
        ])

    if rows:
        rows = merge_rows(rows, 0, 1, 4, keep_cols=[2, 3])
        subtotal = sum(
            ((a.vermogen_snapshot or 0)/1000) * prijs_per_kwh(a) * (a.uren or 0)
            for a in apparaten
        )

        totaal_min = sum(int((a.uren or 0) * 60) for a in apparaten)
        d, r = divmod(totaal_min, 1440)
        u, m = divmod(r, 60)

        elems += make_table(
            "Apparaatgebruik",
            rows,
            ["Naam", "Tijd", "Vermogen", "Tarief", "Totaal"],
            [150, 60, 60, 80, 80],
            subtotal=subtotal,
            extra_info=f"Totale tijd: {d}d {u}u {m}m"
        )





    # Werkuren
    werkuren = all_from_projects("werkuren_regels")

    rows = [[
        f"{w.minuten:.0f} min",
        f"€ {w.uurtarief_snapshot:.2f}/u",
        f"€ {w.uurtarief_snapshot/60:.4f}/min",
        f"€ {(w.minuten/60) * w.uurtarief_snapshot:.2f}"
    ] for w in werkuren]

    if rows:
        rows = merge_rows(rows, 0, 0, 3, keep_cols=[1, 2], hide_qty=True, qty_suffix=" min")
        subtotal = sum((w.minuten/60) * w.uurtarief_snapshot for w in werkuren)

        totaal_min = sum(w.minuten for w in werkuren)
        d, r = divmod(totaal_min, 1440)
        u, m = divmod(r, 60)

        elems += make_table(
            "Werkuren",
            rows,
            ["Tijd", "Tarief/uur", "Tarief/min", "Totaal"],
            [200, 70, 80, 80],
            subtotal=subtotal,
            extra_info=f"Totaal gewerkt: {d}d {u}u {m}m"
        )



    # --- Totaal ---
    subtotaal = (
        sum(r.hoeveelheid * r.prijs_snapshot for r in all_from_projects("regels")) +
        sum(e.hoeveelheid * e.prijs_snapshot for e in all_from_projects("eenmalige_items")) +
        sum(f.lengte_meter * f.prijs_snapshot for f in all_from_projects("filament_regels")) +
        sum(r.gewicht_gram * r.prijs_snapshot for r in all_from_projects("resin_regels")) +
        sum((a.vermogen_snapshot/1000) * prijs_per_kwh(a) * (a.uren or 0) for a in all_from_projects("apparaat_regels")) +
        sum((w.minuten/60) * w.uurtarief_snapshot for w in all_from_projects("werkuren_regels"))
    )
    korting = project.korting if getattr(project, "korting_enabled", False) else 0.0
    btw_percentage = project.btw_percentage if project.btw_enabled else 0.0
    totaal_na_korting = max(subtotaal - korting, 0)
    btw_bedrag = totaal_na_korting * (btw_percentage/100) if project.btw_enabled else 0
    totaal_incl_btw = totaal_na_korting + btw_bedrag

    total_rows = [["Subtotaal:", f"€ {subtotaal:.2f}"]]

    if getattr(project, "korting_enabled", False) and korting > 0:
        total_rows.append(["Korting:", f"- € {korting:.2f}"])
        total_rows.append(["Totaal excl. BTW:", f"€ {totaal_na_korting:.2f}"])
    else:
        totaal_na_korting = subtotaal

    if project.btw_enabled and btw_percentage > 0:
        total_rows.append([f"BTW ({btw_percentage:.0f}%):", f"€ {btw_bedrag:.2f}"])
        total_rows.append(["Totaal incl. BTW:", f"€ {totaal_incl_btw:.2f}"])
    else:
        total_rows.append(["Totaal:", f"€ {totaal_incl_btw:.2f}"])

    total_table = Table(total_rows, colWidths=[350,100])
    total_table.setStyle(TableStyle([
        ("ALIGN",(1,0),(-1,-1),"RIGHT"),
        ("FONTNAME",(0,0),(-1,-1),"Helvetica-Bold"),
        ("FONTSIZE",(0,0),(-1,-1),11),
    ]))
    elems.append(total_table)

    # Build PDF
    doc.build(elems)
    pdf = buffer.getvalue(); buffer.close()
    filename = f"Offerte_{project.naam.replace(' ','_')}.pdf"
    return send_file(io.BytesIO(pdf), mimetype="application/pdf", download_name=filename, as_attachment=True)



@app.route("/instellingen/hard-reset", methods=["GET", "POST"])
def hard_reset():
    if request.method == "POST":
        # Alle tabellen leegmaken
        from sqlalchemy import text
        meta = db.metadata
        for table in reversed(meta.sorted_tables):
            db.session.execute(table.delete())
        db.session.commit()
        flash("⚠️ Alle tabellen zijn leeggemaakt. Het systeem is opnieuw gestart.", "danger")
        return redirect(url_for("dashboard"))

    return render_template("hard_reset.html")





@app.route("/berekeningen")
def berekeningen():
    return render_template("berekeningen.html")


# ---------- MAIN ----------
if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5001, debug=True)
