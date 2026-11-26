"""Fill one farmer's account with a complete, believable farm: six years of history
for cattle, goats, sheep and chickens, a pharmacy with a full ledger, and workers
who recorded part of it. Made for presenting the system.

    python -m seeds.presentation_farm --email you@example.com            load it
    python -m seeds.presentation_farm --email you@example.com --wipe     take it all out again

Register the farmer account in the app first (the script will not create the farmer,
because the farmer is the person who logs in on the day).

WHY a generator and not a spreadsheet: six years of weights, vaccinations, milk and a
stock ledger that must add up (no negative balances, every use matched by a delivery)
is thousands of rows. A day-by-day simulation keeps them consistent with each other:
an animal can only be weighed, treated or sold while it is on the farm, a calf's
mother is on the farm when it is born, and a medicine is only used if it is on the shelf.
The same seed always gives the same farm, so a second run reproduces the first.
"""
import argparse
import math
import random
import sys
from datetime import date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

from app import create_app
from app.extensions import bcrypt, db
from app.models import (BreedingRecord, CommercialInfo, Departure, HealthMedicine, HealthRecord, HerdActivity,
                        Livestock, MortalityRecord, PharmacyItem, ProductionData, StockMovement, User, Worker,
                        WeightRecord)
from app.models.livestock import TAG_PREFIXES
from app.stock import add_line, undo_line
from ml.reference import (AGE_LIMIT_DAYS, CONDITIONS, DEWORMER, FIRST_BIRTH_AGE_DAYS, GESTATION_DAYS,
                          SPECIES_INFO, SPRAY_PRODUCT)

# ----------------------------------------------------------------------------------------------
# What the farm looks like. Everything below is a plain table so it is easy to change.
# ----------------------------------------------------------------------------------------------
STARTING_HERD = {   # animals on the farm on the first day: (adult females, adult males, young)
    "CATTLE": (11, 3, 5), "GOAT": (20, 4, 8), "SHEEP": (22, 4, 10), "CHICKEN": (24, 3, 3),
}
CAP = {"CATTLE": 28, "GOAT": 48, "SHEEP": 52, "CHICKEN": 42}      # herd size the farmer keeps; extras are sold
NAMES = {"CATTLE": ["Nyokabi", "Wanjiku", "Njeri", "Atieno", "Chebet", "Wambui", "Akinyi", "Mwende", "Nduta",
                    "Kerubo", "Zawadi", "Amani", "Baraka", "Simba", "Jabali", "Tembo", "Chui", "Duma", "Kipepeo",
                    "Malkia", "Furaha", "Neema", "Tumaini", "Upendo", "Rehema", "Subira", "Shujaa", "Bahati",
                    "Imani", "Zuri", "Maua", "Pendo", "Sifa", "Tamu", "Wema", "Heri", "Jasiri", "Kito"]}
COATS = ["black and white", "brown", "red-brown", "fawn", "white with black patches", "grey", "dark brown", "tan"]
TEMPERAMENT = ["calm", "gentle", "quiet", "alert", "friendly", "a little nervous", "strong", "easy to handle"]

NORMAL_TEMP = {sp: info["normal_temp"] for sp, info in SPECIES_INFO.items()}
BIRTH_WEIGHT = {"CATTLE": 32.0, "GOAT": 3.0, "SHEEP": 3.6, "CHICKEN": 0.04}
ADULT_WEIGHT = {("CATTLE", "FEMALE"): 430, ("CATTLE", "MALE"): 540, ("GOAT", "FEMALE"): 38, ("GOAT", "MALE"): 52,
                ("SHEEP", "FEMALE"): 36, ("SHEEP", "MALE"): 50, ("CHICKEN", "FEMALE"): 2.1, ("CHICKEN", "MALE"): 3.1}
GROWTH_DAYS = {"CATTLE": 330, "GOAT": 200, "SHEEP": 190, "CHICKEN": 90}      # how quickly each species grows up
SALE_AGE = {"CATTLE": 2 * 365, "GOAT": 365, "SHEEP": 365, "CHICKEN": 140}
OLD_AGE = {"CATTLE": 10 * 365, "GOAT": 7 * 365, "SHEEP": 7 * 365, "CHICKEN": 3 * 365}
REST_AFTER_BIRTH = {"CATTLE": 70, "GOAT": 60, "SHEEP": 60}
MEAN_WAIT = {"CATTLE": 110, "GOAT": 80, "SHEEP": 90}           # days (on average) before she is bred again
ILLNESS_PER_YEAR = {"CATTLE": 0.8, "GOAT": 0.6, "SHEEP": 0.6, "CHICKEN": 0.45}
RANK_WEIGHT = {"common": 6, "occasional": 2, "rare": 0.3}
DEWORM_DOSE = {"CATTLE": "30 ml", "GOAT": "5 ml", "SHEEP": "5 ml", "CHICKEN": "1 g"}

# The vaccination plan: (species, vaccine, days between rounds, first round after the start)
VACCINE_PLAN = [
    ("CATTLE", "FMD vaccine", 182, 20), ("GOAT", "FMD vaccine", 182, 23), ("SHEEP", "FMD vaccine", 182, 26),
    ("CATTLE", "Lumpy skin vaccine", 365, 50), ("CATTLE", "Blackquarter vaccine", 182, 75),
    ("GOAT", "CCPP vaccine", 182, 40), ("GOAT", "PPR vaccine", 365, 100), ("SHEEP", "PPR vaccine", 365, 105),
    ("GOAT", "Sheep and goat pox vaccine", 365, 130), ("SHEEP", "Sheep and goat pox vaccine", 365, 135),
    ("CHICKEN", "Newcastle vaccine", 91, 10),
]

# name: (what it treats, kind, unit, reorder level, size of one delivery, price per unit in KES, supplier)
V, AG, KV = "vaccine", "Thika Agrovet", "KEVEVAPI, Embakasi"
PHARMACY = {
    "Bupalex": ("East Coast Fever", "MEDICINE", "ml", 60, 200, 70, AG),
    "Oxytetracycline 10% LA": ("Infections, fever, pneumonia", "MEDICINE", "ml", 200, 1000, 4.5, AG),
    "Penstrep": ("Mastitis, wounds, pneumonia", "MEDICINE", "ml", 80, 400, 9, "Juja Vet Supplies"),
    "Dexamethasone (Dexa)": ("Inflammation, fever", "MEDICINE", "ml", 50, 200, 8, AG),
    "Histacine": ("Allergies, lung problems", "MEDICINE", "ml", 30, 100, 12, AG),
    "S-Dime liquid": ("Diarrhoea (scouring)", "MEDICINE", "ml", 50, 300, 3, "Juja Vet Supplies"),
    "Methoxicash": ("Infections", "MEDICINE", "ml", 40, 100, 10, AG),
    "Amprolium": ("Coccidiosis", "MEDICINE", "g", 60, 300, 1.5, "Makongeni Agrovet"),
    "Triclabendazole": ("Liver fluke", "DEWORMER", "ml", 40, 250, 6, "Makongeni Agrovet"),
    "Ivermectin injection": ("Internal and external parasites, mange", "DEWORMER", "ml", 40, 200, 9, AG),
    "Nilzan": ("Gastrointestinal worms", "DEWORMER", "ml", 300, 2000, 2.5, AG),
    "Poultry dewormer": ("Worms in chickens", "DEWORMER", "sachets", 3, 12, 60, "Makongeni Agrovet"),
    "Dip Dominex": ("Ticks", "ACARICIDE", "ml", 600, 2500, 1.2, AG),
    "Magadi salt": ("Washing (Orf), salt", "SUPPLEMENT", "kg", 5, 25, 40, AG),
    "Mack lick salt": ("Minerals", "SUPPLEMENT", "kg", 10, 50, 120, AG),
    "Nutri-Vit": ("Vitamins", "SUPPLEMENT", "bottles", 2, 6, 450, AG),
    "FMD vaccine": ("Foot and Mouth Disease", "VACCINE", "doses", 100, 300, 60, KV),
    "Lumpy skin vaccine": ("Lumpy skin disease", "VACCINE", "doses", 40, 100, 40, KV),
    "Blackquarter vaccine": ("Blackquarter", "VACCINE", "doses", 40, 100, 35, KV),
    "CCPP vaccine": ("Contagious caprine pleuropneumonia", "VACCINE", "doses", 40, 100, 30, KV),
    "PPR vaccine": ("Peste des petits ruminants", "VACCINE", "doses", 60, 200, 25, KV),
    "Sheep and goat pox vaccine": ("Sheep and goat pox", "VACCINE", "doses", 60, 200, 25, KV),
    "Newcastle vaccine": ("Newcastle disease", "VACCINE", "doses", 60, 200, 6, KV),
}
# Medicine per illness: (medicine, {species: amount}); 'x' = same for every species. Amounts are
# for one animal, in the medicine's own unit. An illness not listed is treated with supportive care.
C, G, S, H = "CATTLE", "GOAT", "SHEEP", "CHICKEN"
TREAT = {
    "East Coast Fever": [("Bupalex", {C: 12}), ("Oxytetracycline 10% LA", {C: 25}), ("Dexamethasone (Dexa)", {C: 10})],
    "Calf scours": [("S-Dime liquid", {C: 15})],
    "Coccidiosis": [("Amprolium", {C: 20, G: 6, S: 6, H: 2})],
    "Gastrointestinal worms": [("Nilzan", {C: 30, G: 5, S: 5}), ("Poultry dewormer", {H: 0.1})],
    "Liver fluke": [("Triclabendazole", {C: 15, S: 5})],
    "Mastitis": [("Penstrep", {C: 20, G: 6})],
    "Foot rot": [("Oxytetracycline 10% LA", {C: 15, G: 4, S: 4})],
    "Blackquarter": [("Penstrep", {C: 40}), ("Dexamethasone (Dexa)", {C: 8})],
    "Retained afterbirth": [("Oxytetracycline 10% LA", {C: 25, G: 6, S: 6}), ("Penstrep", {C: 20})],
    "Pneumonia": [("Oxytetracycline 10% LA", {G: 8, S: 8}), ("Histacine", {S: 2})],
    "Bacterial respiratory disease": [("Oxytetracycline 10% LA", {H: 0.5})],
    "Lungworm": [("Ivermectin injection", {G: 2, S: 2})],
    "Mange": [("Ivermectin injection", {G: 1.5, S: 1.5})],
    "Vulval infection": [("Methoxicash", {G: 5}), ("Magadi salt", {G: 0.1})],
    "Diarrhoea": [("S-Dime liquid", {G: 5, S: 5})],
    "Dermatophilosis": [("Oxytetracycline 10% LA", {G: 5})],
    "Leg paralysis (suspected heartwater)": [("Oxytetracycline 10% LA", {S: 8})],
    "Foot and Mouth Disease": [("Oxytetracycline 10% LA", {C: 20, G: 6, S: 6})],
    "External parasites": [("Ivermectin injection", {H: 0.1})],
    "Bacterial enteritis": [("Oxytetracycline 10% LA", {H: 0.4})],
}
SYMPTOMS = {
    "East Coast Fever": "High fever, swollen lymph nodes, off feed, laboured breathing",
    "Pneumonia": "Coughing, nasal discharge, fast breathing, dull",
    "Gastrointestinal worms": "Thin, rough coat, pale eyes, soft droppings",
    "Mastitis": "Hot swollen udder, clotted milk, kicks when milked",
    "Foot rot": "Limping, swollen hoof with a bad smell",
    "Coccidiosis": "Bloody droppings, weak, ruffled feathers or hunched stance",
    "Calf scours": "Watery droppings, sunken eyes, not suckling well",
    "Injury": "Cut on the leg from the fence, bleeding",
    "Liver fluke": "Bottle jaw, weight loss, weak after wet weather",
    "Diarrhoea": "Loose droppings for two days, drinking a lot",
    "Mange": "Scratching, hair loss, scabs on the neck",
    "Orf": "Scabby sores around the mouth and lips",
    "Flystrike": "Maggots in a wound near the tail, restless",
    "Bacterial respiratory disease": "Sneezing, gasping, runny eyes",
    "Footpad dermatitis": "Sores under the feet, reluctant to walk",
    "Wounds and pecking": "Bare patches and wounds from pecking",
}
GENERIC_SYMPTOM = {True: "Fever, dull, not eating well, standing apart from the others",
                   False: "Not eating as usual, weak, reported by the herdsman"}
BIRTH_NOTES = ["Easy birth, up and suckling within the hour", "Normal delivery at night, checked in the morning",
               "Delivered in the paddock, mother and young both well", "Slightly slow delivery, no help needed",
               "Born in the early morning, strong and suckling", "Normal birth, afterbirth passed in a few hours"]
LOSS_NOTES = ["Aborted after the long rains, cause not found", "Young born dead, breech delivery",
              "Aborted two weeks before the due date", "Born dead after a difficult delivery, vet called"]
BUYERS = ["Mwangi Butchery, Thika", "Kamau Brothers Butchery", "Njoroge (neighbour)", "Maua Meat Traders",
          "Juja Farm Market trader", "Ruiru Livestock Agents", "Mama Wairimu (neighbour)", "Kiambu Meat Suppliers"]
SALE_PLACES = ["Thika Livestock Market", "Farm gate", "Juja market", "Kiambu auction", "Ruiru market", "Maragwa market"]
SELLERS = ["Kiambu Livestock Auction", "Ndarugo Dairy Farm", "Mama Wanjiku (neighbour)", "Maragwa Breeders",
           "Githunguri Dairy Farmers", "Nyeri Livestock Market"]
BUY_PLACES = ["Kiambu", "Ndarugo", "Thika", "Maragwa", "Githunguri", "Nyeri"]
DEPARTURES = [   # reason, species to pick from, what the notes say
    ("GIVEN_AWAY", ("GOAT", "SHEEP"), "Given to a relative for a wedding feast; agreed with the farmer"),
    ("SLAUGHTERED", ("GOAT", "SHEEP"), "Slaughtered for Christmas and shared with the workers"),
    ("LOST", ("GOAT", "SHEEP", "CATTLE"), "Strayed during the long rains; searched for two days and not found"),
    ("STOLEN", ("GOAT", "SHEEP", "CHICKEN"), "Taken from the shed at night; reported to the local chief"),
    ("MISSING", ("GOAT", "SHEEP", "CHICKEN"), "Missing at the monthly head count; gate was found open"),
    ("OTHER", ("CATTLE", "GOAT"), "Sent to a relative's farm to breed, not coming back"),
    ("SLAUGHTERED", ("GOAT", "SHEEP"), "Slaughtered for a family funeral"),
    ("GIVEN_AWAY", ("SHEEP", "CHICKEN"), "Given to a neighbour who lost their flock to disease"),
    ("MISSING", ("GOAT", "SHEEP"), "Not seen since the flood; assumed swept away"),
    ("STOLEN", ("GOAT", "SHEEP"), "Stolen while grazing at the roadside"),
]
WORKERS = [   # name, username, phone, days after the start that they joined
    ("Wanjiru Kamau", "wanjiru.kamau", "0712345601", 0), ("Peter Otieno", "peter.otieno", "0723456702", 0),
    ("Grace Achieng", "grace.achieng", "0734567803", 400), ("Joseph Mwangi", "joseph.mwangi", "0745678904", 900),
    ("Mercy Chebet", "mercy.chebet", "0756789005", 1300),
]
PLAN_VACCINES = sorted({vaccine for _, vaccine, _, _ in VACCINE_PLAN})
THIKA = (-1.0333, 37.0693)


def shorten(text, limit):
    return text if len(text) <= limit else text[:limit - 1] + "…"


def years_old(dob, day):
    return (day - dob).days // 365


class Animal:
    """What the generator remembers about one animal (the database row is `obj`)."""

    def __init__(self, obj, species, sex, breed, dob, arrived, rng):
        self.obj, self.sp, self.sex, self.breed, self.dob, self.arrived = obj, species, sex, breed, dob, arrived
        self.castrated = obj.castrated
        self.last_birth = None
        self.pregnant = False
        self.last_ill = None
        self.alive = True
        self.next_weigh = arrived + timedelta(days=rng.randint(5, 60))
        self.peak = rng.uniform(14, 26) if species == "CATTLE" else rng.uniform(1.5, 3.2)   # milk at the best week

    def age_days(self, day):
        return (day - self.dob).days


class Farm:
    def __init__(self, farm_id, farmer_user, workers, start, today, seed):
        self.rng = random.Random(seed)
        self.farm_id, self.start, self.today = farm_id, start, today
        self.farmer = SimpleNamespace(name=farmer_user.name, user_id=farmer_user.id, is_farmer=True, joined=0)
        self.staff = [SimpleNamespace(name=w.name, user_id=w.id, is_farmer=False, joined=join)
                      for w, join in workers]
        self.unchecked_from = today - timedelta(days=3)      # workers' last three days wait for the farmer to check
        self.items = {}
        self.on = {sp: [] for sp in STARTING_HERD}
        self.counters = {sp: 0 for sp in STARTING_HERD}
        self.due = {}                    # day -> pregnancies and hatchings that finish that day
        self.reorders = {}               # item name -> day its delivery arrives
        self.counts = {}
        self.name_pool = list(NAMES["CATTLE"])
        self.rng.shuffle(self.name_pool)

    # ------------------------------------------------------------------ small helpers
    def bump(self, key, n=1):
        self.counts[key] = self.counts.get(key, 0) + n

    def add(self, obj, key):
        db.session.add(obj)
        self.bump(key)
        return obj

    def actor(self, day, farmer_share=0.2):
        """Who recorded this: the farmer now and then, otherwise a worker who had joined by then."""
        available = [w for w in self.staff if (day - self.start).days >= w.joined]
        if not available or self.rng.random() < farmer_share:
            return self.farmer
        return self.rng.choice(available)

    def by(self, actor):
        return "the farmer" if actor.is_farmer else actor.name

    def next_tag(self, sp):
        self.counters[sp] += 1
        return f"{TAG_PREFIXES[sp]}{self.counters[sp]:03d}"

    def entire_males(self, sp, day):
        return [a for a in self.on[sp] if a.sex == "MALE" and not a.castrated
                and a.age_days(day) >= FIRST_BIRTH_AGE_DAYS.get(sp, 150)]

    # ------------------------------------------------------------------ the pharmacy
    def make_item(self, name, actor_user_id):
        disease, kind, unit, reorder, batch, price, supplier = PHARMACY[name]
        item = PharmacyItem(farmer_id=self.farm_id, name=name, disease=disease, kind=kind, unit=unit, quantity=0,
                            reorder_level=reorder, added_by=actor_user_id, checked=True,
                            added_at=datetime.combine(self.start, datetime.min.time()),
                            notes=f"Bought from {supplier}; usually ordered {batch:g} {unit} at a time.")
        db.session.add(item)
        self.items[name] = item
        add_line(item, "OPENING", batch, self.start, actor_user_id, remarks="Stock on the shelf when the pharmacy was set up")
        self.bump("stock lines")

    def receive(self, item, day, amount=None):
        disease, kind, unit, reorder, batch, price, supplier = PHARMACY[item.name]
        amount = amount or batch
        months = 12 if kind == "VACCINE" else self.rng.randint(18, 30)
        add_line(item, "RECEIVED", amount, day, self.farmer.user_id, remarks="Delivery",
                 cost=Decimal(str(round(amount * price * self.rng.uniform(0.95, 1.08), 2))), supplier=supplier,
                 expiry_date=day + timedelta(days=30 * months))
        item.reorder_asked_by = item.reorder_asked_at = None
        self.bump("stock lines")

    def use(self, name, amount, day, actor, remarks, **links):
        """Take a medicine off the shelf. If the shelf is short the delivery 'arrives' first, so the
        balance can never go below zero; if this use brings it to the reorder level, a delivery is booked."""
        item = self.items[name]
        if item.quantity < amount:
            self.receive(item, day, max(PHARMACY[name][4], amount * 2))
        add_line(item, "USED", amount, day, actor.user_id, checked=actor.is_farmer or day < self.unchecked_from,
                 remarks=remarks, **links)
        self.bump("stock lines")
        if item.quantity <= item.reorder_level and name not in self.reorders:
            self.reorders[name] = day + timedelta(days=self.rng.randint(2, 7))
        return item

    def deliveries(self, day):
        for name, due in list(self.reorders.items()):
            if due <= day:
                self.receive(self.items[name], day)
                del self.reorders[name]

    # ------------------------------------------------------------------ animals
    def new_animal(self, sp, sex, breed, dob, arrived, castrated=False, dam=None, birth=None, about=""):
        tag = self.next_tag(sp)
        looks = f"{self.rng.choice(COATS)}" if sp != "CHICKEN" else self.rng.choice(["brown", "black", "speckled", "white", "red"])
        word = {"CATTLE": ("cow", "bull"), "GOAT": ("doe", "buck"), "SHEEP": ("ewe", "ram"), "CHICKEN": ("hen", "cock")}[sp]
        kind = word[0] if sex == "FEMALE" else word[1]
        if castrated:
            kind = {"CATTLE": "steer", "GOAT": "wether", "SHEEP": "wether"}.get(sp, kind)
        name = ""
        if sp == "CATTLE":
            name = f"Named {self.name_pool[self.counters[sp] % len(self.name_pool)]}. "
        description = f"{name}{looks.capitalize()} {breed} {kind}, {self.rng.choice(TEMPERAMENT)}. {about}".strip()
        obj = Livestock(farmer_id=self.farm_id, tag_number=tag, species=sp, gender=sex, breed=breed,
                        date_of_birth=dob, description=description, castrated=castrated)
        if birth is not None:
            obj.birth_event = birth
        db.session.add(obj)
        animal = Animal(obj, sp, sex, breed, dob, arrived, self.rng)
        self.on[sp].append(animal)
        self.bump(f"animals ({sp.lower()})")
        return animal

    def leave(self, a):
        a.alive = False
        self.on[a.sp].remove(a)

    def die(self, a, day, cause, notes, actor):
        self.leave(a)
        self.add(MortalityRecord(animal=a.obj, date_of_death=day, age_at_death=years_old(a.dob, day),
                                 cause_of_death=cause, description=f"{notes} Recorded by {self.by(actor)}."), "deaths")

    def weigh(self, a, day, note_ill=True):
        age = max(a.age_days(day), 0)
        adult, birth = ADULT_WEIGHT[(a.sp, a.sex)], BIRTH_WEIGHT[a.sp]
        w = birth + (adult - birth) * (1 - math.exp(-age / GROWTH_DAYS[a.sp]))
        w *= self.rng.gauss(1.0, 0.04)
        if a.last_ill and (day - a.last_ill).days < 14:
            w *= 0.94                       # sick animals lose weight
        digits = 2 if a.sp == "CHICKEN" else 1
        self.add(WeightRecord(animal=a.obj, date=day, weight=max(round(w, digits), 0.03)), "weights")

    # ------------------------------------------------------------------ one illness, with its follow-ups
    def illness(self, a, cond, day, force_actor=None):
        rng, sp = self.rng, a.sp
        actor = force_actor or self.actor(day)
        a.last_ill = day
        fever = cond.fever
        temp = round(NORMAL_TEMP[sp] + (rng.uniform(1.0, 2.2) if fever else rng.uniform(-0.3, 0.4)), 1)
        symptom = SYMPTOMS.get(cond.name, GENERIC_SYMPTOM[fever])
        record = HealthRecord(animal=a.obj, date=day, record_type="ILLNESS", disease=cond.name, temperature=temp,
                              description=f"{symptom}. Reported by {self.by(actor)}.")
        self.give(record, a, cond, day, actor, full=True)
        self.add(record, "illnesses")
        died = rng.random() < cond.death_chance
        died_on = day + timedelta(days=rng.randint(1, 4)) if died else None
        if cond.name in ("Foot and Mouth Disease", "Rift Valley Fever", "Newcastle disease") and rng.random() < 0.2:
            died, died_on = True, day + timedelta(days=rng.randint(1, 3))
        for step in sorted(rng.sample([1, 2, 3], rng.choice([0, 1, 1, 2]))):
            when = day + timedelta(days=step)
            if when > self.today or (died_on and when > died_on) or not a.alive:
                break
            follow = HealthRecord(animal=a.obj, date=when, record_type="TREATMENT", disease=cond.name,
                                  temperature=round(temp - 0.4 * step if fever else NORMAL_TEMP[sp], 1),
                                  description=f"Repeat treatment (day {step + 1}). Given by {self.by(actor)}.")
            self.give(follow, a, cond, when, actor, full=False)
            self.add(follow, "follow-up treatments")
        if died and died_on <= self.today and a.alive:
            self.die(a, died_on, cond.name, f"Died despite treatment, {(died_on - day).days} day(s) after it was first noticed.",
                     actor)

    def give(self, record, a, cond, day, actor, full):
        """Attach the medicines (and take them off the pharmacy shelf) for this illness."""
        lines = [(name, amounts[a.sp]) for name, amounts in TREAT.get(cond.name, []) if a.sp in amounts]
        if not full:
            lines = lines[:1]
        if not lines:
            record.treatment = shorten(cond.treatment, 100)
            record.dosage = "Supportive care"
            return
        for name, amount in lines:
            item = self.use(name, amount, day, actor, remarks=cond.name, animal=a.obj, health_record=record)
            record.medicines.append(HealthMedicine(item=item, name=name, amount=amount, unit=item.unit))
        record.treatment = shorten(", ".join(name for name, _ in lines), 100)
        record.dosage = shorten(", ".join(f"{amount:g} {self.items[name].unit}" for name, amount in lines), 50)

    def random_illness(self, a, day):
        pool, weights = [], []
        age = a.age_days(day)
        for c in CONDITIONS[a.sp]:
            if c.group == "M" or c.after_birth or (c.sex and c.sex != a.sex):
                continue
            if c.name == "Calf scours" and age >= 120:
                continue
            if (c.min_age_days and age < c.min_age_days) or (c.max_age_days and age >= c.max_age_days):
                continue
            weight = RANK_WEIGHT[c.rank] * (0.15 if c.group == "A" else 1.0)     # this farm vaccinates
            if c.environment == "ticks":
                weight *= 1.3
            pool.append(c)
            weights.append(weight)
        return self.rng.choices(pool, weights)[0]

    # ------------------------------------------------------------------ days
    def births(self, day):
        rng = self.rng
        for sp in ("CATTLE", "GOAT", "SHEEP"):
            sires = self.entire_males(sp, day)
            for dam in self.on[sp]:
                if (dam.sex != "FEMALE" or dam.pregnant or dam.age_days(day) < FIRST_BIRTH_AGE_DAYS[sp]
                        or not sires):
                    continue
                if dam.last_birth and (day - dam.last_birth).days < REST_AFTER_BIRTH[sp]:
                    continue
                if rng.random() < 1 / MEAN_WAIT[sp]:
                    dam.pregnant = True
                    due = day + timedelta(days=GESTATION_DAYS[sp] + rng.randint(-5, 5))
                    record = BreedingRecord(dam=dam.obj, sire=rng.choice(sires).obj, status="EXPECTANT",
                                            expected_delivery_date=day + timedelta(days=GESTATION_DAYS[sp]),
                                            num_stillborn=0, notes="Served by the farm's own male; pregnancy confirmed at the next check.")
                    self.add(record, "breeding records")
                    self.due.setdefault(due, []).append((dam, record, sp))
        # chickens: a broody hen sits on a clutch for 21 days
        cocks = self.entire_males("CHICKEN", day)
        for hen in self.on["CHICKEN"]:
            if hen.sex == "FEMALE" and not hen.pregnant and hen.age_days(day) >= 180 and cocks and rng.random() < 1 / 260:
                hen.pregnant = True
                eggs = rng.randint(4, 9)
                record = BreedingRecord(dam=hen.obj, sire=rng.choice(cocks).obj, status="EXPECTANT", num_stillborn=0,
                                        expected_delivery_date=day + timedelta(days=21),
                                        notes=f"Hen sitting on {eggs} eggs.")
                self.add(record, "breeding records")
                self.due.setdefault(day + timedelta(days=21), []).append((hen, record, ("CHICKEN", eggs)))

    def deliveries_due(self, day):
        rng = self.rng
        for dam, record, info in self.due.pop(day, []):
            dam.pregnant = False
            sp = info if isinstance(info, str) else info[0]
            actor = self.actor(day)
            if not dam.alive:
                record.status, record.actual_delivery_date = "NO BIRTH", day
                record.notes = "The mother was no longer on the farm at the due date."
                continue
            if sp == "CHICKEN":
                eggs = info[1]
                hatched = max(0, eggs - rng.randint(0, 3))
                record.num_stillborn = eggs - hatched
                record.actual_delivery_date = day
                if hatched == 0:
                    record.status, record.notes = "NO BIRTH", f"Clutch of {eggs} eggs, none hatched (the hen left the nest)."
                    continue
                record.status = "SUCCESSFUL BIRTH"
                record.notes = f"Clutch of {eggs} eggs, {hatched} hatched. Recorded by {self.by(actor)}."
                dam.last_birth = day
                for _ in range(hatched):
                    self.newborn(dam, record, day, "CHICKEN", actor)
                continue
            dam.last_birth = day
            record.actual_delivery_date = day
            roll = rng.random()
            if roll < 0.07:
                record.status, record.num_stillborn = "NO BIRTH", rng.choice([0, 1])
                record.notes = f"{rng.choice(LOSS_NOTES)}. Recorded by {self.by(actor)}."
                continue
            twins = {"CATTLE": 0.03, "GOAT": 0.35, "SHEEP": 0.2}[sp]
            litter = 1 + (rng.random() < twins) + (sp == "GOAT" and rng.random() < 0.08)
            stillborn = 1 if rng.random() < 0.06 else 0
            alive = max(litter - stillborn, 0)
            record.num_stillborn = stillborn
            if alive == 0:
                record.status, record.notes = "NO BIRTH", f"Born dead. Recorded by {self.by(actor)}."
                continue
            record.status = "SUCCESSFUL BIRTH"
            record.notes = f"{rng.choice(BIRTH_NOTES)}. Recorded by {self.by(actor)}."
            for _ in range(alive):
                self.newborn(dam, record, day, sp, actor)
            if sp == "CATTLE" and rng.random() < 0.05:          # the odd birth problem
                cond = next(c for c in CONDITIONS[sp] if c.name == "Retained afterbirth")
                self.illness(dam, cond, day + timedelta(days=1), force_actor=actor)

    def newborn(self, dam, record, day, sp, actor):
        rng = self.rng
        sex = rng.choice(["MALE", "FEMALE"])
        kid = self.new_animal(sp, sex, dam.breed, day, day, dam=dam, birth=record,
                              about=f"Born on the farm to {dam.obj.tag_number}.")
        self.weigh(kid, day)
        kid.next_weigh = day + timedelta(days=rng.randint(30, 60))
        chance = {"CATTLE": 0.05, "GOAT": 0.08, "SHEEP": 0.08, "CHICKEN": 0.1}[sp]
        if rng.random() < chance:
            died_on = day + timedelta(days=rng.randint(0, 14))
            if died_on <= self.today:
                cause = "Predator (hawk)" if sp == "CHICKEN" else "Weak at birth / starvation"
                note = "Taken by a hawk." if sp == "CHICKEN" else "Born weak, did not suckle."
                self.die(kid, died_on, cause, note, actor)

    def illnesses(self, day):
        rng = self.rng
        season = 1.5 if day.month in (3, 4, 5, 10, 11) else 0.8
        for sp in self.on:
            base = ILLNESS_PER_YEAR[sp] * season / 365
            for a in list(self.on[sp]):
                if a.last_ill and (day - a.last_ill).days < 10:
                    continue
                young = 1.3 if a.age_days(day) < 180 else 1.0
                if rng.random() < base * young and a.age_days(day) > 3:
                    self.illness(a, self.random_illness(a, day), day)

    def sessions(self, day):
        """Group work: spraying, deworming and vaccination rounds, one row per session."""
        rng, offset = self.rng, (day - self.start).days
        for sp, every in (("CATTLE", 14), ("GOAT", 28), ("SHEEP", 28)):
            if offset % every == {"CATTLE": 3, "GOAT": 10, "SHEEP": 12}[sp] and self.on[sp]:
                actor, n = self.actor(day, 0.05), len(self.on[sp])
                session = HerdActivity(farmer_id=self.farm_id, species=sp, date=day, activity="TICK_SPRAY",
                                       product=SPRAY_PRODUCT,
                                       notes=f"{n} {sp.lower()} sprayed by {self.by(actor)}; every animal sprayed on the legs, belly and ears.")
                self.add(session, "group sessions")
                self.use(SPRAY_PRODUCT, n * (8 if sp == "CATTLE" else 4), day, actor,
                         remarks=f"Tick spraying, {n} {sp.lower()}", activity=session)
        for sp in self.on:
            if offset % 91 == {"CATTLE": 30, "GOAT": 33, "SHEEP": 36, "CHICKEN": 39}[sp]:
                self.group_round(day, sp, DEWORMER[sp], "DEWORMING")
        for sp, vaccine, every, first in VACCINE_PLAN:
            if offset >= first and (offset - first) % every == 0:
                self.group_round(day, sp, vaccine, "VACCINATION")

    def group_round(self, day, sp, product, activity):
        eligible = [a for a in self.on[sp] if a.age_days(day) >= (30 if activity == "DEWORMING" else 60)]
        if not eligible:
            return
        actor = self.actor(day, 0.1)
        verb = "dewormed" if activity == "DEWORMING" else "vaccinated"
        session = HerdActivity(farmer_id=self.farm_id, species=sp, date=day, activity=activity, product=product,
                               notes=f"{len(eligible)} {sp.lower()} {verb} by {self.by(actor)}; the ones under two months were left out.")
        self.add(session, "group sessions")
        for a in eligible:
            if activity == "DEWORMING":      # same wording the Group treatment page writes
                self.add(HealthRecord(animal=a.obj, date=day, record_type="TREATMENT", treatment=product,
                                      dosage=DEWORM_DOSE[sp], description="Routine deworming"), "deworming records")
            else:
                self.add(HealthRecord(animal=a.obj, date=day, record_type="VACCINATION", treatment=product,
                                      dosage="1 dose", description="Group vaccination"), "vaccination records")
        amount = len(eligible) * (1 if activity == "VACCINATION" else {"CATTLE": 30, "GOAT": 5, "SHEEP": 5, "CHICKEN": 0.04}[sp])
        self.use(product, round(amount, 2), day, actor, remarks=f"{activity.title()}, {len(eligible)} {sp.lower()}", activity=session)

    def checkups(self, day):
        rng = self.rng
        for sp in ("CATTLE", "GOAT", "SHEEP"):
            for a in self.on[sp]:
                if a.age_days(day) < 90:
                    continue
                actor = self.actor(day, 0.3)
                score = rng.choice([2.5, 3, 3, 3.5, 3.5, 4])
                self.add(HealthRecord(animal=a.obj, date=day, record_type="CHECKUP",
                                      temperature=round(NORMAL_TEMP[sp] + rng.uniform(-0.3, 0.3), 1),
                                      description=f"Yearly check-up: body condition {score}/5, coat and eyes normal, hooves checked. "
                                                  f"Done by {self.by(actor)}."), "check-ups")

    def weighing(self, day):
        rng = self.rng
        for sp in self.on:
            for a in self.on[sp]:
                if a.next_weigh <= day:
                    self.weigh(a, day)
                    a.next_weigh = day + timedelta(days=rng.randint(150, 210) if sp == "CHICKEN" else rng.randint(60, 100))

    def production(self, day):
        rng = self.rng
        if day.weekday() != 0:
            return
        for a in self.on["CATTLE"]:
            t = (day - a.last_birth).days if a.last_birth else None
            if a.sex == "FEMALE" and t is not None and 5 <= t <= 305:
                litres = a.peak * (t / 45) * math.exp(1 - t / 45) * rng.uniform(0.9, 1.1)
                self.add(ProductionData(animal=a.obj, date=day, item="Milk", yield_amount=round(min(max(litres, 2), 45), 1),
                                        metric="L"), "milk records")
        for a in self.on["GOAT"]:
            t = (day - a.last_birth).days if a.last_birth else None
            if a.sex == "FEMALE" and t is not None and 7 <= t <= 160:
                litres = a.peak * (t / 30) * math.exp(1 - t / 30) * rng.uniform(0.9, 1.1)
                self.add(ProductionData(animal=a.obj, date=day, item="Milk", yield_amount=round(min(max(litres, 0.3), 5), 1),
                                        metric="L"), "milk records")
        if day.isocalendar()[1] % 2 == 0:
            for a in self.on["CHICKEN"]:
                if a.sex == "FEMALE" and a.age_days(day) >= 160:
                    self.add(ProductionData(animal=a.obj, date=day, item="Eggs", yield_amount=float(rng.choice([1, 1, 1, 1, 0, 2])),
                                            metric="eggs"), "egg records")

    # ------------------------------------------------------------------ buying and selling
    def sell(self, a, day, price, what="Sold"):
        self.weigh(a, day)
        self.leave(a)
        self.add(CommercialInfo(animal=a.obj, transaction_type="SELL", date=day, amount=round(price, -2) if price > 2000 else round(price, -1),
                                other_party=self.rng.choice(BUYERS), location=self.rng.choice(SALE_PLACES)), "sales")

    def buy(self, sp, sex, day, age_days, price):
        rng = self.rng
        breed = rng.choice(SPECIES_INFO[sp]["breeds"])
        a = self.new_animal(sp, sex, breed, day - timedelta(days=age_days), day, castrated=False,
                            about="Bought in to improve the herd.")
        self.weigh(a, day)
        self.add(CommercialInfo(animal=a.obj, transaction_type="BUY", date=day, amount=round(price, -2) if price > 2000 else round(price, -1),
                                other_party=rng.choice(SELLERS), location=rng.choice(BUY_PLACES)), "purchases")
        return a

    def market(self, day):
        rng = self.rng
        december = day.month == 12 and day.day == 15
        if day.day != 1 and not december:
            return
        prices = {"CATTLE": (65_000, 140_000), "GOAT": (6_500, 12_500), "SHEEP": (6_000, 11_000), "CHICKEN": (450, 900)}
        for sp in self.on:
            herd = self.on[sp]
            excess = len(herd) - CAP[sp]
            males = [a for a in herd if a.sex == "MALE" and a.age_days(day) >= SALE_AGE[sp]
                     and (a.castrated or len(self.entire_males(sp, day)) > (3 if sp == "CHICKEN" else 1))]
            old = [a for a in herd if a.sex == "FEMALE" and a.age_days(day) >= OLD_AGE[sp] - 365]
            pool = sorted(males, key=lambda a: a.dob) + sorted(old, key=lambda a: a.dob)
            want = max(excess, 0) + (round(len(males) * 0.4) if december else 0)
            if len(pool) < want:
                # Not enough surplus males or old females: sell the next-oldest adult females too, so the herd
                # never grows past what the farmer keeps. The herd's breeding males are never sold here.
                spare = [a for a in herd if a not in pool and a.age_days(day) >= SALE_AGE[sp]
                         and (a.sex == "FEMALE" or a.castrated)]
                pool += sorted(spare, key=lambda a: a.dob, reverse=True)
            for a in pool[:want]:
                low, high = prices[sp]
                if a in old and a.sex == "FEMALE":
                    low, high = low * 0.55, high * 0.6                     # a cull cow sells for less
                self.sell(a, day, rng.uniform(low, high) * (1.1 if december else 1.0))

    def purchases(self, day):
        if not (day.month == 2 and day.day == 10):
            return
        rng = self.rng
        for sp in self.on:
            if not self.entire_males(sp, day):
                self.buy(sp, "MALE", day, {"CATTLE": 900, "GOAT": 500, "SHEEP": 520, "CHICKEN": 200}[sp],
                         {"CATTLE": 120_000, "GOAT": 14_000, "SHEEP": 12_000, "CHICKEN": 1_200}[sp] * rng.uniform(0.9, 1.15))
        for sp, count, age, price in (("GOAT", 2, 450, 10_500), ("SHEEP", 2, 480, 9_500), ("CHICKEN", 5, 170, 750),
                                      ("CATTLE", 1 if day.year % 2 == 0 else 0, 1000, 105_000)):
            if len(self.on[sp]) < CAP[sp] - 4:
                for _ in range(count):
                    self.buy(sp, "FEMALE", day, age, price * rng.uniform(0.9, 1.15))

    def old_age(self, day):
        if day.day != 20:
            return
        rng = self.rng
        for sp in self.on:
            for a in list(self.on[sp]):
                if a.age_days(day) > OLD_AGE[sp] + 120:
                    if rng.random() < 0.5:
                        self.sell(a, day, {"CATTLE": 45_000, "GOAT": 4_000, "SHEEP": 3_800, "CHICKEN": 350}[sp] * rng.uniform(0.9, 1.2))
                    else:
                        self.die(a, day, "Old age", "Found weak and unable to rise; put down by the vet's advice." if sp == "CATTLE" else "Died quietly of old age.", self.actor(day))

    def departures(self, plan, day):
        for when, (reason, species, note) in plan:
            if when == day:
                for sp in species:
                    candidates = [a for a in self.on[sp] if not a.pregnant and not (a.sex == "MALE" and not a.castrated
                                  and len(self.entire_males(sp, day)) <= 1)]
                    if candidates:
                        a = self.rng.choice(candidates)
                        self.leave(a)
                        self.add(Departure(animal=a.obj, date=day, reason=reason,
                                           description=f"{note}. Recorded by {self.by(self.actor(day))}."), "departures")
                        break

    # ------------------------------------------------------------------ the whole timeline
    def run(self):
        rng, start, today = self.rng, self.start, self.today
        # The starting herd.
        for sp, (females, males, young) in STARTING_HERD.items():
            breeds = SPECIES_INFO[sp]["breeds"]
            for i in range(females + males + young):
                sex = "FEMALE" if i < females else "MALE" if i < females + males else rng.choice(["MALE", "FEMALE"])
                if i < females + males:
                    age = rng.randint(int(FIRST_BIRTH_AGE_DAYS.get(sp, 200)) + 100, OLD_AGE[sp] - 500)
                else:
                    age = rng.randint(30, 330)
                castrated = sp != "CHICKEN" and sex == "MALE" and i >= females + 1 and rng.random() < 0.5
                a = self.new_animal(sp, sex, rng.choice(breeds), start - timedelta(days=age), start, castrated=castrated,
                                    about="One of the farm's first animals.")
                if sp in ("CATTLE", "GOAT") and sex == "FEMALE" and age > 1000 and rng.random() < 0.6:
                    a.last_birth = start - timedelta(days=rng.randint(30, 200))     # already in milk when the records begin
                self.weigh(a, start)
        # A first-ever delivery of each medicine on the shelf, then the history.
        for name in PHARMACY:
            self.make_item(name, self.farmer.user_id)
        departures = [(start + timedelta(days=rng.randint(120, (today - start).days - 30)), d) for d in DEPARTURES]
        corrections = {start + timedelta(days=rng.randint(700, 1100)): ("Histacine", 0.4, "Expired bottles thrown away"),
                       start + timedelta(days=rng.randint(1200, 1600)): ("Penstrep", 0.7, "Counted the shelf: some lost in the flood")}
        day = start
        while day <= today:
            self.deliveries(day)
            self.deliveries_due(day)
            self.births(day)
            self.illnesses(day)
            self.sessions(day)
            self.weighing(day)
            self.production(day)
            self.market(day)
            self.purchases(day)
            self.old_age(day)
            self.departures(departures, day)
            if day.month == 1 and day.day == 12:
                self.checkups(day)
            if day in corrections:
                name, keep, why = corrections[day]
                item = self.items[name]
                add_line(item, "CORRECTED", float(round(item.quantity * keep)), day, self.farmer.user_id, remarks=why)
                self.bump("stock lines")
            day += timedelta(days=1)
        self.finish()

    def finish(self):
        """The last few days: things a farmer would see on the dashboard today."""
        rng, today = self.rng, self.today
        # An animal marked for sale or culling, so the Market tile is not empty.
        marked = 0
        for sp, why in (("CATTLE", ("SELL", "Fattened steer, ready for the December market")),
                        ("CATTLE", ("CULL", "Old, low milk yield for two seasons")),
                        ("GOAT", ("SELL", "Young buck, surplus to breeding")),
                        ("GOAT", ("CULL", "Third bad mastitis this year")),
                        ("SHEEP", ("SELL", "Fat wether, good weight")),
                        ("SHEEP", ("CULL", "Old ewe, poor lambing")),
                        ("CHICKEN", ("CULL", "Stopped laying"))):
            pool = [a for a in self.on[sp] if a.obj.market_status is None and a.age_days(today) > 300]
            if pool:
                a = rng.choice(sorted(pool, key=lambda x: x.dob)[:6])
                a.obj.market_status, a.obj.market_note = why
                a.obj.market_marked_on = today - timedelta(days=rng.randint(3, 40))
                marked += 1
        self.bump("marked for market", marked)
        # A medicine nearly out and one out completely, so the Pharmacy shows red and amber.
        bupalex, sdime = self.items["Bupalex"], self.items["S-Dime liquid"]
        self.reorders.pop("Bupalex", None)
        self.reorders.pop("S-Dime liquid", None)
        add_line(bupalex, "CORRECTED", 0.0, today - timedelta(days=2), self.farmer.user_id,
                 remarks="Last bottle used up; waiting for the agrovet")
        add_line(sdime, "CORRECTED", float(sdime.reorder_level - 12), today - timedelta(days=1), self.farmer.user_id,
                 remarks="Counted the shelf: running low")
        # A worker asks for a reorder, and one adds a medicine the farmer has not yet checked.
        worker = rng.choice(self.staff)
        pen = self.items["Penstrep"]
        pen.reorder_asked_by, pen.reorder_asked_at = worker.user_id, datetime.combine(today - timedelta(days=1), datetime.min.time())
        new = PharmacyItem(farmer_id=self.farm_id, name="Vitamin AD3E injection", disease="Weak or run-down animals", kind="MEDICINE",
                           unit="ml", quantity=0, reorder_level=20, added_by=worker.user_id, checked=False,
                           notes="Added by a worker after the agrovet visit.",
                           added_at=datetime.combine(today - timedelta(days=2), datetime.min.time()))
        db.session.add(new)
        add_line(new, "OPENING", 100.0, today - timedelta(days=2), worker.user_id, checked=False,
                 remarks="Bought at the agrovet in Thika")
        # A worker's mistake (120 ml instead of 12) that the farmer cancelled: shows the UNDONE line.
        pen_before = self.items["Penstrep"]
        if pen_before.quantity < 130:
            self.receive(pen_before, today - timedelta(days=7))
        mistake = add_line(pen_before, "USED", 120.0, today - timedelta(days=6), worker.user_id, checked=False,
                           remarks="Mastitis (typed 120 instead of 12)")
        db.session.flush()
        undo_line(mistake, self.farmer.user_id)
        self.bump("stock lines", 4)


# ------------------------------------------------------------------------------------------
def wipe(farm_id):
    """Remove every record on this farm, children before parents, and the workers this script made."""
    animal_ids = db.session.query(Livestock.animal_id).filter_by(farmer_id=farm_id)
    health_ids = db.session.query(HealthRecord.h_record_id).filter(HealthRecord.animal_id.in_(animal_ids))
    item_ids = db.session.query(PharmacyItem.item_id).filter_by(farmer_id=farm_id)
    removed = {}
    removed["stock_movements"] = StockMovement.query.filter(StockMovement.item_id.in_(item_ids)).delete(synchronize_session=False)
    removed["health_medicines"] = HealthMedicine.query.filter(HealthMedicine.h_record_id.in_(health_ids)).delete(synchronize_session=False)
    Livestock.query.filter_by(farmer_id=farm_id).update({"b_record_id": None}, synchronize_session=False)
    for model in (HealthRecord, WeightRecord, ProductionData, CommercialInfo, MortalityRecord, Departure):
        removed[model.__tablename__] = model.query.filter(model.animal_id.in_(animal_ids)).delete(synchronize_session=False)
    removed["breeding_record"] = BreedingRecord.query.filter(BreedingRecord.animal_id.in_(animal_ids)).delete(synchronize_session=False)
    removed["livestock"] = Livestock.query.filter_by(farmer_id=farm_id).delete(synchronize_session=False)
    removed["herd_activities"] = HerdActivity.query.filter_by(farmer_id=farm_id).delete(synchronize_session=False)
    removed["pharmacy_items"] = PharmacyItem.query.filter_by(farmer_id=farm_id).delete(synchronize_session=False)
    usernames = [username for _, username, _, _ in WORKERS]
    seeded = User.query.filter(User.username.in_(usernames)).all()
    for user in seeded:
        if user.worker is not None and user.worker.farmer_id == farm_id:
            db.session.delete(user.worker)
            db.session.delete(user)
            removed["workers"] = removed.get("workers", 0) + 1
    return removed


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--email", required=True, help="the farmer's email (the account must exist)")
    parser.add_argument("--wipe", action="store_true", help="remove everything on this farm instead of loading")
    parser.add_argument("--yes", action="store_true", help="do not ask before wiping")
    parser.add_argument("--years", type=int, default=6, help="years of history (default 6)")
    parser.add_argument("--workers", type=int, default=4, help="how many workers to register, 1 to 5 (default 4)")
    parser.add_argument("--worker-password", default="Worker#2026", help="password given to every seeded worker")
    parser.add_argument("--seed", type=int, default=2026)
    args = parser.parse_args()

    app = create_app()
    with app.app_context():
        user = User.query.filter_by(email=args.email.strip().lower()).first()
        if user is None or user.farmer is None:
            sys.exit(f"No farmer account with the email {args.email}. Register it in the app first.")
        farm_id = user.farmer.farmer_id
        existing = Livestock.query.filter_by(farmer_id=farm_id).count()

        if args.wipe:
            if not args.yes and input(f"This deletes ALL {existing} animals and records on {user.email}'s farm. "
                                      f"Type the email to confirm: ").strip().lower() != user.email:
                sys.exit("Not confirmed. Nothing was deleted.")
            for table, n in wipe(farm_id).items():
                print(f"  {table}: {n}")
            db.session.commit()
            print("Farm emptied.")
            return
        if existing:
            sys.exit(f"This farm already has {existing} animals. Run again with --wipe first, or use a new account.")
        if not 1 <= args.workers <= len(WORKERS):
            sys.exit(f"--workers must be between 1 and {len(WORKERS)}.")

        today = date.today()
        start = today - timedelta(days=365 * args.years + 20)
        farmer = user.farmer
        # The farm's details, only where the farmer has not set them.
        if not farmer.location_name:
            farmer.location_name = "Kilima Farm, Thika"
        if farmer.latitude is None:
            farmer.latitude, farmer.longitude = THIKA
        if not user.phone:
            user.phone = "0700123456"

        workers = []
        for name, username, phone, joined in WORKERS[:args.workers]:
            account = User.query.filter_by(username=username).first()
            if account is None:
                account = User(name=name, username=username, phone=phone,
                               password_hash=bcrypt.generate_password_hash(args.worker_password).decode("utf-8"))
                db.session.add(account)
                db.session.flush()
                db.session.add(Worker(user_id=account.id, farmer_id=farm_id))
            workers.append((account, joined))

        print(f"Building {args.years} years of records for {user.email} ({start} to {today})...")
        farm = Farm(farm_id, user, workers, start, today, args.seed)
        try:
            farm.run()
            db.session.commit()                  # all or nothing
        except Exception:
            db.session.rollback()
            raise
        print("Added:")
        for key in sorted(farm.counts):
            print(f"  {key}: {farm.counts[key]}")
        print(f"\nAnimals on the farm today: " + ", ".join(f"{len(v)} {k.lower()}" for k, v in farm.on.items()))
        print("\nLog in as the farmer with the email and password you registered.")
        print("Workers (password for all: " + args.worker_password + "):")
        for account, _ in workers:
            print(f"  {account.name}: username {account.username}")


if __name__ == "__main__":
    main()
