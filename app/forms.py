from datetime import date

from flask import request
from flask_wtf import FlaskForm
from flask_wtf.file import FileAllowed, FileField, FileRequired
from sqlalchemy import func
from wtforms import Form as RowForm
from wtforms import (BooleanField, DateField, FieldList, FloatField, FormField, IntegerField, PasswordField, RadioField, SelectField,
                     SelectMultipleField, StringField, SubmitField, TextAreaField, widgets)
from wtforms.validators import (DataRequired, Email, EqualTo, InputRequired, Length, NumberRange, Optional, Regexp, ValidationError)

from app.farm import still_on_farm, tag_in_use
from app.models import Livestock, PharmacyItem, ProductionData, User
from app.models.departure import REASONS
from app.models.pharmacy import KINDS, UNITS
from ml.reference import VACCINES

def strip_spaces(value):
    return value.strip() if isinstance(value, str) else value


def normalise_email(value):
    return value.strip().lower() if isinstance(value, str) else value


def normalise_tag(value):
    """Turn " g 014 " into "G014", so one tag can't be saved twice in two spellings."""
    return value.replace(" ", "").upper() if isinstance(value, str) else value


class FarmerRegistrationForm(FlaskForm):
    name = StringField("Full name", filters=[strip_spaces], validators=[DataRequired(), Length(max=100)])
    email = StringField("Email", filters=[normalise_email], validators=[DataRequired(), Email(), Length(max=150)])
    phone = StringField("Phone (optional)", filters=[strip_spaces], validators=[Optional(), Length(max=20)])
    # The farm: its name is needed, its location is optional here because the
    # farmer can also set it later on the Settings page. The name is saved in
    # the same column the Settings page uses (farmers.location_name), so the
    # weather shows it too.
    location_name = StringField("Farm name", filters=[strip_spaces], validators=[DataRequired(), Length(max=100)],
                                description="Input the name of your Farm")
    latitude = FloatField("Latitude (optional)", validators=[
        Optional(), NumberRange(-90, 90, "Latitude is between -90 and 90.")])
    longitude = FloatField("Longitude (optional)", validators=[
        Optional(), NumberRange(-180, 180, "Longitude is between -180 and 180.")])
    password = PasswordField(
        "Password", validators=[DataRequired(), Length(min=8, message="Use at least 8 characters.")]
    )
    confirm_password = PasswordField(
        "Confirm password",
        validators=[DataRequired(), EqualTo("password", message="The passwords don't match.")],
    )
    submit = SubmitField("Create account")

    def validate_email(self, field):
        if User.query.filter_by(email=field.data).first():
            raise ValidationError("An account with this email already exists.")

    def validate(self, extra_validators=None):
        ok = super().validate(extra_validators)
        # A point on the map needs both numbers: give both, or leave both empty.
        # (Checked here and not in a validate_longitude method, because Optional()
        # stops the checks of an empty box before such a method would run.)
        if (self.latitude.data is None) != (self.longitude.data is None) \
                and not (self.latitude.errors or self.longitude.errors):
            self.longitude.errors.append("Give both the latitude and the longitude, or leave both empty.")
            ok = False
        return ok


class LoginForm(FlaskForm):
    """The farmer door. No Email() check here: if a worker types their
    username by mistake, the login code can still point them to their door."""
    email = StringField("Email", filters=[normalise_email], validators=[DataRequired()])
    password = PasswordField("Password", validators=[DataRequired()])
    submit = SubmitField("Log in")


class WorkerLoginForm(FlaskForm):
    """The worker door: the username and password the farmer gave them."""
    username = StringField("Username", filters=[normalise_email], validators=[DataRequired()])
    password = PasswordField("Password", validators=[DataRequired()])
    submit = SubmitField("Log in")


# Lower-case letters, numbers, dots, dashes and underscores, 3 to 30 of them,
# e.g. "wanjiru" or "john.k". Stored lower-case, so "Wanjiru" and "wanjiru"
# are the same person.
USERNAME_RULE = Regexp(r"^[a-z0-9._-]{3,30}$",
                       message="Use 3 to 30 letters, numbers, dots, dashes or underscores (no spaces).")

class WorkerCreationForm(FlaskForm):
    """The farmer adds a worker. Workers have a username, not an email:
    password resets and emails belong to the farmer's account only."""
    name = StringField("Full name", filters=[strip_spaces], validators=[DataRequired(), Length(max=100)])
    username = StringField("Username", filters=[normalise_email], validators=[DataRequired(), USERNAME_RULE])
    phone = StringField("Phone (optional)", filters=[strip_spaces], validators=[Optional(), Length(max=20)])
    password = PasswordField(
        "Password", validators=[DataRequired(), Length(min=8, message="Use at least 8 characters.")]
    )
    confirm_password = PasswordField(
        "Confirm password",
        validators=[DataRequired(), EqualTo("password", message="The passwords don't match.")],
    )
    submit = SubmitField("Add worker")

    def validate_username(self, field):
        if User.query.filter_by(username=field.data).first():
            raise ValidationError("That username is taken. Try adding a number, e.g. wanjiru2.")


class RequestResetForm(FlaskForm):
    email = StringField("Email", filters=[normalise_email], validators=[DataRequired(), Email()])
    submit = SubmitField("Send reset link")


class ResetPasswordForm(FlaskForm):
    """A new password: used from the emailed link (farmers) and by a farmer
    setting a new password for one of their workers."""
    password = PasswordField(
        "New password", validators=[DataRequired(), Length(min=8, message="Use at least 8 characters.")]
    )
    confirm_password = PasswordField(
        "Confirm new password",
        validators=[DataRequired(), EqualTo("password", message="The passwords don't match.")],
    )
    submit = SubmitField("Save new password")

class FarmSettingsForm(FlaskForm):
    """Where the farm is, for the weather and the disease alerts. The
    "Use my current location" button fills in the two numbers from the
    phone's or laptop's location; they can also be copied from Google Maps."""
    location_name = StringField("Farm or place name", validators=[DataRequired(), Length(max=100)],
                                description="Shown with the weather, e.g. \"Kwetu Farm, Thika\".")
    latitude = FloatField("Latitude", validators=[InputRequired("Enter the latitude."),
                          NumberRange(-90, 90, "Latitude is between -90 and 90.")],
                          description="Kenya runs from about -4.7 (south) to 5.0 (north).")
    longitude = FloatField("Longitude", validators=[InputRequired("Enter the longitude."),
                           NumberRange(-180, 180, "Longitude is between -180 and 180.")],
                           description="Kenya runs from about 33.9 (west) to 41.9 (east).")
    submit = SubmitField("Save location")
    
class ImportFileForm(FlaskForm):
    """Upload box on the import page"""
    file = FileField("CSV file", validators=[FileRequired(message="Choose a file to upload."),
                                             FileAllowed(["csv"], "Upload a .csv file (in Excel: Save As, CSV).")])
    submit = SubmitField("Check and import")


class AnimalForm(FlaskForm):
    """The General record: the animal's basic details."""
    tag_number = StringField("Tag number", filters=[normalise_tag], validators=[
        DataRequired(message="Every animal needs a tag number."),
        Length(max=20),
        Regexp(r"^[A-Z0-9-]+$", message="Use only letters, numbers and hyphens, for example G014."),
    ])
    gender = SelectField("Sex", choices=[("", "Choose one"), ("FEMALE", "Female"), ("MALE", "Male")],
                         validators=[DataRequired(message="Choose female or male.")])
    castrated = BooleanField("Castrated (a steer, or a wether for goats and sheep)")
    breed = StringField("Breed (optional)", filters=[strip_spaces], validators=[Optional(), Length(max=50)])    
    date_of_birth = DateField("Date of birth (optional)", validators=[Optional()])
    description = TextAreaField("Notes (optional)", filters=[strip_spaces], validators=[Optional(), Length(max=500)])
    submit = SubmitField("Save animal")

    def __init__(self, farm_id, animal=None, **kwargs):
        super().__init__(obj=animal, **kwargs)        # obj fills the boxes when editing
        self.farm_id = farm_id
        self.animal_id = animal.animal_id if animal else None

    def validate_tag_number(self, field):
        # When editing, the animal's own tag doesn't count as "taken".
        if tag_in_use(self.farm_id, field.data, except_animal_id=self.animal_id):
            raise ValidationError("Another animal on this farm already has this tag.")

    def validate_date_of_birth(self, field):
        if field.data and field.data > date.today():
            raise ValidationError("The date of birth can't be in the future.")

    def validate_castrated(self, field):
        if field.data and self.gender.data == "FEMALE":
            raise ValidationError("Only a male can be castrated. Untick it, or change the sex.")

def check_record_date(field, animal):
    """A record can't be dated in the future, or before the animal was born."""
    if field.data and field.data > date.today():
        raise ValidationError("The date can't be in the future.")
    if field.data and animal.date_of_birth and field.data < animal.date_of_birth:
        raise ValidationError(f"{animal.tag_number} was born on {animal.date_of_birth:%d %b %Y}, so the date can't be earlier.")

def farm_pharmacy(farm_id):
    """This farm's medicines, by id as text (the way a form sends it back).

    Health records and group treatments use this so a treatment can take
    the medicine off the pharmacy stock in the same step. When the form is
    being saved, the rows are locked until the commit, so two people using
    the last of a bottle at the same moment are checked one after the
    other. (SQLite, used by the tests, ignores the lock harmlessly.)"""
    query = PharmacyItem.query.filter_by(farmer_id=farm_id).order_by(PharmacyItem.name)
    if request.method == "POST":
        query = query.with_for_update()
    return {str(item.item_id): item for item in query}


def stock_label(item):
    return f"{item.name} ({item.quantity:g} {item.unit} left)"


def add_pharmacy_choices(form, farm_id):
    """Fill a group treatment's "From the pharmacy" box with this farm's medicines."""
    form.pharmacy = farm_pharmacy(farm_id)
    form.medicine.choices = [("", "Not from the pharmacy")] + [
        (key, stock_label(item)) for key, item in form.pharmacy.items()]


def check_pharmacy_use(form):
    """If a medicine was picked, an amount is needed and must be in stock.
    Returns False (with the message under the box) if not."""
    item = form.chosen_medicine
    if item is None:
        return True
    amount = form.medicine_amount.data
    if amount is None or amount <= 0:
        form.medicine_amount.errors.append("Enter how much was used.")
        return False
    if amount > item.quantity:
        form.medicine_amount.errors.append(f"Only {item.quantity:g} {item.unit} in stock.")
        return False
    return True


class PharmacyUseMixin:
    """The two pharmacy boxes, shared by HealthForm and GroupForm."""
    medicine = SelectField("From the pharmacy (optional)", choices=[], default="")
    medicine_amount = FloatField("Amount used", validators=[
        Optional(), NumberRange(min=0, message="It can't be negative.")])

    @property
    def chosen_medicine(self):
        """The PharmacyItem picked, or None."""
        return self.pharmacy.get(self.medicine.data or "")

NEW_MEDICINE = "new"      # the Medicine box's choice for "not in the pharmacy"
MAX_MEDICINES = 10        # rows on one health record


class MedicineRowForm(RowForm):
    """One row of the health form's medicines table: which medicine, the
    dose and its unit. A plain wtforms Form, not a FlaskForm: the health
    form around it already carries the CSRF token."""
    item = SelectField("Medicine", choices=[], default="")
    name = StringField("Name of the medicine", filters=[strip_spaces], validators=[Optional(), Length(max=100)])
    amount = FloatField("Dose", validators=[Optional()])
    unit = SelectField("Unit", choices=[("", "Unit")] + [(u, u) for u in UNITS], default="")

    def is_blank(self):
        return not self.item.data and not self.name.data and self.amount.raw_data in (None, [], [""])


class HealthForm(FlaskForm):
    """A health record: a new illness, a follow-up treatment, a vaccination
    or a check-up, with the medicines given (as many rows as needed)."""
    record_type = RadioField("What happened?", default="ILLNESS", choices=[
        ("ILLNESS", "Fell ill"), ("TREATMENT", "Follow-up treatment"),
        ("VACCINATION", "Vaccinated"), ("CHECKUP", "Check-up"),
    ], validators=[DataRequired(message="Choose what happened.")])
    date = DateField("Date", default=date.today, validators=[DataRequired(message="Enter the date.")])
    disease = StringField("Disease or problem", filters=[strip_spaces], validators=[Optional(), Length(max=100)])
    vaccine = SelectField("Vaccine", choices=[])
    temperature = FloatField("Temperature in °C (optional)", validators=[
        Optional(),
        NumberRange(min=30, max=46, message="That reading isn't possible. Check it: 39.5, not 395."),
    ])
    medicines = FieldList(FormField(MedicineRowForm), min_entries=1, max_entries=MAX_MEDICINES)
    description = TextAreaField("Notes (optional)", filters=[strip_spaces], validators=[Optional(), Length(max=500)])
    submit = SubmitField("Save health record")

    def __init__(self, animal, **kwargs):
        super().__init__(**kwargs)
        self.animal = animal
        self.pharmacy = farm_pharmacy(animal.farmer_id)
        self.given = []
        # Every row offers the same list: the pharmacy's medicines with what
        # is left, and "not in the pharmacy" for one bought for this animal.
        self.medicine_choices = [("", "Choose a medicine"), (NEW_MEDICINE, "Not in the pharmacy: type its name")] + [
            (key, stock_label(item)) for key, item in self.pharmacy.items()]
        for row in self.medicines:
            row.form.item.choices = self.medicine_choices
        # Only the vaccines made for this species can be chosen.
        self.vaccine.choices = [("", "Choose the vaccine")] + [
            (name, name) for name, info in VACCINES.items() if animal.species in info["species"]]

    def validate_date(self, field):
        check_record_date(field, self.animal)

    def validate(self, extra_validators=None):
        valid = super().validate(extra_validators)
        kind = self.record_type.data
        if kind in ("ILLNESS", "TREATMENT") and not self.disease.data:
            self.disease.errors.append("Write the disease or problem.")
            valid = False
        if kind == "VACCINATION" and not self.vaccine.data:
            self.vaccine.errors.append("Choose the vaccine that was given.")
            valid = False
        valid = self.check_medicines() and valid
        if valid and kind == "TREATMENT" and not self.given:
            self.medicines[0].form.item.errors.append("Add the medicine that was given.")
            valid = False
        return valid

    def check_medicines(self):
        """Check every row that was filled in, and collect the medicines in
        self.given as dicts (item, name, amount, unit). Returns False, with
        the message under the box, if a row is wrong:
        - a pharmacy medicine is kept in one unit, so its unit can't change,
          and the doses of it on this record must be in stock;
        - a medicine "not in the pharmacy" needs a name and a unit, and the
          name mustn't be one the pharmacy already has (use the stock then)."""
        stocked = {item.name.lower(): item for item in self.pharmacy.values()}
        needed = {}                               # item_id -> total dose on this record
        valid = True
        self.given = []
        for entry in self.medicines:
            row = entry.form
            if row.is_blank():
                continue
            ok = True
            item = self.pharmacy.get(row.item.data or "")
            # A name typed without choosing (e.g. no JavaScript) counts as a new medicine.
            is_new = row.item.data == NEW_MEDICINE or (not row.item.data and row.name.data)
            if item is not None:
                if row.unit.data and row.unit.data != item.unit:
                    row.unit.errors.append(f"{item.name} is kept in {item.unit} in the pharmacy, "
                                           f"so its unit is {item.unit}.")
                    ok = False
                row.unit.data = item.unit
            elif is_new:
                if not row.name.data:
                    row.name.errors.append("Write the medicine's name.")
                    ok = False
                elif row.name.data.lower() in stocked:
                    found = stocked[row.name.data.lower()]
                    row.name.errors.append(f"{found.name} is already in the pharmacy. Choose it from the "
                                           "list to use what is in stock.")
                    ok = False
                if not row.unit.data:
                    row.unit.errors.append("Choose the unit.")
                    ok = False
            else:
                row.item.errors.append("Choose the medicine, or Not in the pharmacy.")
                ok = False

            if row.amount.data is None or row.amount.data <= 0:
                if not row.amount.errors:
                    row.amount.errors.append("Enter the dose given.")
                ok = False
            elif item is not None:
                needed[item.item_id] = needed.get(item.item_id, 0) + row.amount.data
                if needed[item.item_id] > item.quantity:
                    row.amount.errors.append(f"Only {item.quantity:g} {item.unit} of {item.name} in stock.")
                    ok = False

            if ok:
                self.given.append({"item": item, "name": item.name if item else row.name.data,
                                   "amount": row.amount.data, "unit": row.unit.data})
            valid = valid and ok
        return valid

# The heaviest an animal of each species could weigh, in kg. Anything above
# is a typing mistake (an extra zero), not a real animal.
MAX_WEIGHT_KG = {"CATTLE": 1500, "CHICKEN": 10, "GOAT": 150, "SHEEP": 200}


class WeightForm(FlaskForm):
    """One weigh-in."""
    date = DateField("Date", default=date.today, validators=[DataRequired(message="Enter the date.")])
    weight = FloatField("Weight in kg", validators=[
        # InputRequired, not DataRequired: DataRequired treats 0 as "empty",
        # which would hide the clearer "more than 0" message.
        InputRequired(message="Enter the weight in kg."),
        NumberRange(min=0.01, message="The weight must be more than 0."),
    ])
    submit = SubmitField("Save weight")

    def __init__(self, animal, **kwargs):
        super().__init__(**kwargs)
        self.animal = animal

    def validate_date(self, field):
        check_record_date(field, self.animal)

    def validate_weight(self, field):
        heaviest = MAX_WEIGHT_KG[self.animal.species]
        if field.data and field.data > heaviest:
            raise ValidationError(f"That's heavier than any {self.animal.species.lower()} ({heaviest} kg). Check the reading.")



class GroupForm(PharmacyUseMixin, FlaskForm):    
    """One session of treating a group: tick spraying, deworming or vaccination."""
    date = DateField("Date", default=date.today, validators=[DataRequired(message="Enter the date.")])
    product = StringField("Product used", filters=[strip_spaces], validators=[Optional(), Length(max=100)])
    vaccine = SelectField("Vaccine", choices=[])
    animals = SelectMultipleField("Animals treated", coerce=int, choices=[],
                                  widget=widgets.ListWidget(prefix_label=False),
                                  option_widget=widgets.CheckboxInput())
    notes = TextAreaField("Notes (optional)", filters=[strip_spaces], validators=[Optional(), Length(max=500)])
    submit = SubmitField("Save")

    def __init__(self, activity_key, species, animals, farm_id, **kwargs):
        super().__init__(**kwargs)
        self.activity_key = activity_key
        add_pharmacy_choices(self, farm_id)
        self.by_id = {animal.animal_id: animal for animal in animals}
        self.animals.choices = [(animal.animal_id, animal.tag_number) for animal in animals]
        # A session uses either a vaccine (from a list) or a product (typed),
        # never both. The unused field is removed: left in, the browser would
        # never send it and its check would fail with no box to show why.
        if activity_key == "vaccinate":
            del self.product
            self.vaccine.choices = [("", "Choose the vaccine")] + [
                (name, name) for name, info in VACCINES.items() if species in info["species"]]
        else:
            del self.vaccine

    def validate_date(self, field):
        if field.data and field.data > date.today():
            raise ValidationError("The date can't be in the future.")

    def validate(self, extra_validators=None):
        valid = super().validate(extra_validators)
        if self.activity_key == "vaccinate" and not self.vaccine.data:
            self.vaccine.errors.append("Choose the vaccine that was given.")
            valid = False
        if self.activity_key != "vaccinate" and not self.product.data and self.chosen_medicine is None:            
            self.product.errors.append("Write the product that was used.")
            valid = False
        if self.activity_key != "spray":
            if not self.animals.data:
                self.animals.errors.append("Tick at least one animal.")
                valid = False
            elif self.date.data:
                unborn = [self.by_id[i].tag_number for i in self.animals.data
                          if i in self.by_id and self.by_id[i].date_of_birth and self.by_id[i].date_of_birth > self.date.data]
                if unborn:
                    self.animals.errors.append(f"Not born yet on that date: {', '.join(unborn)}. Untick them.")
                    valid = False
        return check_pharmacy_use(self) and valid



class SaleForm(FlaskForm):
    class SaleForm(FlaskForm):
     """A purchase or a sale of one animal, or identifying it for sale or
    culling. A sale takes the animal off the farm: its status becomes SOLD
    and it drops out of the herd lists. Identifying it only puts it on the
    market list (the dashboard's Market tile); nothing is sold yet."""
    transaction_type = RadioField("What happened?", default="SELL",
                                  choices=[("SELL", "Sold"), ("BUY", "Bought"), ("MARK", "To sell or cull")],
                                  validators=[DataRequired(message="Choose what happened.")])
    date = DateField("Date", default=date.today, validators=[DataRequired(message="Enter the date.")])
    # Needed for a sale or purchase, not for identifying one (checked in validate).
    amount = FloatField("Price in KES", validators=[
        Optional(), NumberRange(min=0, message="The price can't be negative."),
    ])
    market = RadioField("Sell or cull?", default="SELL", choices=[("SELL", "Sell"), ("CULL", "Cull")])
    market_note = StringField("Reason (optional)", filters=[strip_spaces], validators=[Optional(), Length(max=200)])
    other_party = StringField("Sold to / bought from (optional)", filters=[strip_spaces],
                              validators=[Optional(), Length(max=100)])
    location = StringField("Where (optional)", filters=[strip_spaces], validators=[Optional(), Length(max=100)])
    confirm = BooleanField("I understand")
    submit = SubmitField("Save")

    def __init__(self, animal, **kwargs):
        super().__init__(**kwargs)
        self.animal = animal

    def validate_date(self, field):
        check_record_date(field, self.animal)

    def validate(self, extra_validators=None):
        valid = super().validate(extra_validators)
        kind = self.transaction_type.data
        if kind in ("SELL", "BUY") and self.amount.data is None and not self.amount.errors:
            self.amount.errors.append("Enter the price in KES.")
            valid = False
        if kind == "SELL" and not self.confirm.data:
            self.confirm.errors.append("Tick the box to confirm the sale.")
            valid = False
        return valid

class DeathForm(FlaskForm):
    """The death of one animal. Like a sale it takes the animal off the
    farm, so it must be confirmed."""
    date_of_death = DateField("Date of death", default=date.today,
                              validators=[DataRequired(message="Enter the date it died.")])
    cause_of_death = StringField("Cause of death", filters=[strip_spaces], validators=[
        DataRequired(message='Write the cause, or "Unknown" if nobody knows.'), Length(max=100)])
    description = TextAreaField("What happened (optional)", filters=[strip_spaces],
                                validators=[Optional(), Length(max=500)])
    confirm = BooleanField("I understand", validators=[DataRequired(message="Tick the box to confirm.")])
    submit = SubmitField("Save")

    def __init__(self, animal, **kwargs):
        super().__init__(**kwargs)
        self.animal = animal

    def validate_date_of_death(self, field):
        check_record_date(field, self.animal)


class DepartureForm(FlaskForm):
    """An animal that left the farm without being sold or dying on it.
    Like a sale or a death it takes the animal off the farm, so it must be
    confirmed."""
    reason = RadioField("Why did it leave?", choices=list(REASONS.items()),
                        validators=[DataRequired(message="Choose why it left.")])
    date = DateField("Date", default=date.today, validators=[DataRequired(message="Enter the date it left.")])
    description = TextAreaField("Notes", filters=[strip_spaces], validators=[Optional(), Length(max=500)])
    confirm = BooleanField("I understand", validators=[DataRequired(message="Tick the box to confirm.")])
    submit = SubmitField("Save")

    def __init__(self, animal, **kwargs):
        super().__init__(**kwargs)
        self.animal = animal

    def validate_date(self, field):
        check_record_date(field, self.animal)

    def validate(self, extra_validators=None):
        valid = super().validate(extra_validators)
        # "Other" says nothing on its own, so the notes must explain it. This
        # check lives here, not in a validate_description method, because the
        # Optional() rule stops all checks on an empty box.
        if self.reason.data == "OTHER" and not self.description.data:
            self.description.errors.append("Write what happened.")
            valid = False
        return valid

class YoungField(SelectMultipleField):
    """A list of tick boxes, one per young animal that could be linked to a
    birth. The route fills in the choices."""
    def __init__(self, label, **kwargs):
        super().__init__(label, coerce=int, choices=[], widget=widgets.ListWidget(prefix_label=False),
                         option_widget=widgets.CheckboxInput(), **kwargs)


# How far a young one's date of birth may be from the birth date (a birth
# can be written down a day or two late, or the date guessed).
BIRTH_DATE_SLACK_DAYS = 3


def check_young(field, young_by_id, birth_date):
    """Each young one ticked must have been born around the birth date. One
    with no date of birth gets the birth date when it is saved."""
    ok = True
    for animal_id in field.data or []:
        young = young_by_id.get(animal_id)
        if young and young.date_of_birth and abs((young.date_of_birth - birth_date).days) > BIRTH_DATE_SLACK_DAYS:
            field.errors.append(f"{young.tag_number} was born on {young.date_of_birth:%d %b %Y}, not around "
                                f"{birth_date:%d %b %Y}. Untick it, or correct its date of birth first.")
            ok = False
    return ok


def young_label(animal):
    """How a young animal is shown in the tick list, e.g. "G021, female, born 03 Mar 2026"."""
    born = f"born {animal.date_of_birth:%d %b %Y}" if animal.date_of_birth else "no date of birth"
    return f"{animal.tag_number}, {animal.gender.lower()}, {born}"


class BreedingForm(FlaskForm):
    """A breeding event for one female: she was mated (and is now expected
    to give birth), she gave birth, or she lost the pregnancy / the young
    were born dead.

    A birth or a loss closes her open pregnancy record if she has one, so a
    pregnancy and its outcome stay one breeding record. Live young are
    registered first under New animal, then ticked here to link them to
    their mother (or linked later from the birth record)."""

    event = RadioField("What happened?", default="MATED", choices=[
        ("MATED", "Mated / pregnant"), ("BIRTH", "Gave birth"), ("NO_BIRTH", "Lost the pregnancy / born dead"),
    ], validators=[DataRequired(message="Choose what happened.")])
    sire = SelectField("Father (optional)", choices=[])
    mated_on = DateField("Date mated (optional)", validators=[Optional()])
    expected_date = DateField("Expected birth date (optional)", validators=[Optional()])
    birth_date = DateField("Date", validators=[Optional()])
    young = YoungField("Her young (already registered)")
    stillborn = IntegerField("Born dead", default=0, validators=[
        InputRequired(message="Enter a number, 0 if none."), NumberRange(min=0, max=30)])
    notes = TextAreaField("Notes (optional)", filters=[strip_spaces], validators=[Optional(), Length(max=500)])
    submit = SubmitField("Save")

    def __init__(self, dam, males, open_record, young, **kwargs):
        super().__init__(**kwargs)
        self.dam = dam
        self.open_record = open_record
        self.sire.choices = [("", "Not known / not on this farm")] + [
            (str(male.animal_id), male.tag_number) for male in males]
        self.young_by_id = {animal.animal_id: animal for animal in young}
        self.young.choices = [(animal.animal_id, young_label(animal)) for animal in young]

    def validate(self, extra_validators=None):
        valid = super().validate(extra_validators)
        event, today = self.event.data, date.today()

        def problem(field, message):
            field.errors.append(message)
            return False

        if event == "MATED":
            if self.open_record is not None:
                due = self.open_record.expected_delivery_date
                valid = problem(self.event, f"{self.dam.tag_number} is already recorded as pregnant"
                                            f"{f', due {due:%d %b %Y}' if due else ''}. Record the birth or the loss instead.")
            if self.mated_on.data:
                if self.mated_on.data > today:
                    valid = problem(self.mated_on, "The date can't be in the future.")
                elif self.dam.date_of_birth and self.mated_on.data < self.dam.date_of_birth:
                    valid = problem(self.mated_on, f"{self.dam.tag_number} wasn't born yet on that date.")
                if self.expected_date.data and self.expected_date.data <= self.mated_on.data:
                    valid = problem(self.expected_date, "The birth must be after the mating.")
        else:
            if not self.birth_date.data:
                valid = problem(self.birth_date, "Enter the date.")
            else:
                try:
                    check_record_date(self.birth_date, self.dam)
                except ValidationError as error:
                    valid = problem(self.birth_date, str(error))
                if event == "BIRTH" and not check_young(self.young, self.young_by_id, self.birth_date.data):
                    valid = False
        return valid


class LinkYoungForm(FlaskForm):
    """Link (or unlink) registered young to a birth that is already recorded."""
    young = YoungField("Her young")
    submit = SubmitField("Save")

    def __init__(self, record, young, **kwargs):
        super().__init__(**kwargs)
        self.record = record
        self.young_by_id = {animal.animal_id: animal for animal in young}
        self.young.choices = [(animal.animal_id, young_label(animal)) for animal in young]

    def validate(self, extra_validators=None):
        valid = super().validate(extra_validators)
        return check_young(self.young, self.young_by_id, self.record.actual_delivery_date) and valid





class ProductionForm(FlaskForm):
    """One day's milk or eggs from one female. One record per day keeps the
    totals honest: two records for the same day would count it twice."""
    date = DateField("Date", default=date.today, validators=[DataRequired(message="Enter the date.")])
    amount = FloatField("Amount", validators=[
        InputRequired(message="Enter the amount, 0 if none."),
        NumberRange(min=0, message="The amount can't be negative."),
    ])
    submit = SubmitField("Save")

    def __init__(self, animal, product, **kwargs):
        super().__init__(**kwargs)
        self.animal = animal
        self.product = product            # e.g. {"item": "Milk", "metric": "L", "max": 60, ...}

    def validate_date(self, field):
        check_record_date(field, self.animal)
        earlier = ProductionData.query.filter_by(animal_id=self.animal.animal_id, date=field.data,
                                                 item=self.product["item"]).first()
        if earlier:
            raise ValidationError(f"{self.animal.tag_number} already has a {self.product['item'].lower()} record for "
                                  f"{field.data:%d %b %Y} ({earlier.yield_amount:g} {earlier.metric}). Add today's total once.")

    def validate_amount(self, field):
        most = self.product["max"]
        if field.data is not None and self.product["metric"] == "eggs" and field.data != int(field.data):
            raise ValidationError("Count whole eggs.")
        if field.data is not None and field.data > most:
            raise ValidationError(f"More than {most:g} {self.product['metric']} in a day isn't likely. Check the amount.")


class AmountField(FloatField):
    """A FloatField that shows 50, not 50.0, when a form is filled in again."""
    def _value(self):
        if self.raw_data:
            return self.raw_data[0]
        return f"{self.data:g}" if self.data is not None else ""


def not_in_future(form, field):
    if field.data and field.data > date.today():
        raise ValidationError("The date can't be in the future.")


class MedicineForm(FlaskForm):
    """Adding a medicine (one new page in the ledger), or editing one."""
    name = StringField("Medicine name", filters=[strip_spaces], validators=[
        DataRequired(message="Write the medicine's name."), Length(max=100)])
    disease = StringField("Treats", filters=[strip_spaces], validators=[
        DataRequired(message="Write what it treats."), Length(max=100)])
    kind = SelectField("Type", choices=list(KINDS.items()))
    unit = SelectField("Unit", choices=[(u, u) for u in UNITS])
    quantity = AmountField("In stock now", validators=[
        InputRequired(message="Enter what is on the shelf, 0 if none."), NumberRange(min=0, message="It can't be negative.")])
    reorder_level = AmountField("Reorder at", validators=[
        InputRequired(message="Enter when to reorder, 0 if never."), NumberRange(min=0, message="It can't be negative.")])
    notes = TextAreaField("Notes (optional)", filters=[strip_spaces], validators=[Optional(), Length(max=500)])
    submit = SubmitField("Save")

    def __init__(self, farm_id, item=None, **kwargs):
        super().__init__(obj=item, **kwargs)
        self.farm_id = farm_id
        self.item_id = item.item_id if item else None
        if item is not None:
            del self.quantity            # once added, the balance only changes through ledger lines

    def validate_name(self, field):
        query = PharmacyItem.query.filter(PharmacyItem.farmer_id == self.farm_id,
                                          func.lower(PharmacyItem.name) == field.data.lower())
        if self.item_id is not None:
            query = query.filter(PharmacyItem.item_id != self.item_id)
        if query.first():
            raise ValidationError("The pharmacy already has a medicine with this name.")


class UseForm(FlaskForm):
    """Some of a medicine was used: a "Used" line in its ledger."""
    date = DateField("Date", default=date.today, validators=[DataRequired(message="Enter the date."), not_in_future])
    amount = AmountField("Amount", validators=[
        InputRequired(message="Enter the amount used."), NumberRange(min=0, message="It can't be negative.")])
    animal_id = SelectField("Animal (optional)", choices=[])
    reason = StringField("Reason", filters=[strip_spaces], validators=[
        DataRequired(message="Say why it was used."), Length(max=200)])
    submit = SubmitField("Save")

    def __init__(self, item, **kwargs):
        super().__init__(**kwargs)
        self.item = item
        self.amount.label.text = f"Amount ({item.unit})"
        # Only this farm's animals still on the farm can be chosen, so an
        # animal id from another farm is refused as "Not a valid choice".
        animals = (Livestock.query.filter(Livestock.farmer_id == item.farmer_id, still_on_farm())
                   .order_by(Livestock.species, Livestock.tag_number).all())
        self.animal_id.choices = [("", "None / a group")] + [
            (str(a.animal_id), f"{a.tag_number} ({a.species.lower()})") for a in animals]

    def validate_amount(self, field):
        if field.data == 0:
            raise ValidationError("Enter more than 0.")
        if field.data is not None and field.data > self.item.quantity:
            raise ValidationError(f"Only {self.item.quantity:g} {self.item.unit} in stock.")

    @property
    def animal(self):
        """The chosen animal's id as a number, or None."""
        return int(self.animal_id.data) if self.animal_id.data else None


class DeliveryForm(FlaskForm):
    """New stock arrived: a "Received" line in the ledger."""
    date = DateField("Date", default=date.today, validators=[DataRequired(message="Enter the date."), not_in_future])
    amount = AmountField("Amount", validators=[
        InputRequired(message="Enter the amount received."), NumberRange(min=0, message="It can't be negative.")])
    cost = AmountField("Cost in KES (optional)", validators=[Optional(), NumberRange(min=0, message="It can't be negative.")])
    supplier = StringField("Supplier (optional)", filters=[strip_spaces], validators=[Optional(), Length(max=100)])
    expiry_date = DateField("Expiry date (optional)", validators=[Optional()])
    submit = SubmitField("Save")

    def __init__(self, item, **kwargs):
        super().__init__(**kwargs)
        self.amount.label.text = f"Amount ({item.unit})"

    def validate_amount(self, field):
        if field.data == 0:
            raise ValidationError("Enter more than 0.")


class CorrectStockForm(FlaskForm):
    """The farmer setting the balance to what is really on the shelf."""
    amount = AmountField("On the shelf now", validators=[
        InputRequired(message="Enter what is on the shelf, 0 if none."), NumberRange(min=0, message="It can't be negative.")])
    reason = StringField("Reason", filters=[strip_spaces], validators=[
        DataRequired(message="Say why, e.g. expired or lent out."), Length(max=200)])
    submit = SubmitField("Save")

    def __init__(self, item, **kwargs):
        super().__init__(**kwargs)
        self.amount.label.text = f"On the shelf now ({item.unit})"