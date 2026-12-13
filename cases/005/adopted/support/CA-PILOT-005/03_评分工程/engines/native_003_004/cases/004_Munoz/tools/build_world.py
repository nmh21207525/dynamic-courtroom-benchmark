#!/usr/bin/env python3
"""Build the CA-PILOT-004 (Munoz-derived) case world.

One authored source of truth (this file) produces:
  world/documents/*.md|txt|json  -- file corpus, both sides' binders
  world/facts.jsonl              -- every checkable fact, with provenance tier
  world/roles/*.json             -- witness role cards + memories
  world/timeline.json
  world/manifest.json
  world/provenance.md            -- anchor vs authored crosswalk

All names are pseudonyms. Authored facts are fiction consistent with the
anchor facts and the 2003-2004 procedural setting.
Run: python3 -I tools/build_world.py
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "world" / "documents"
WORLD = ROOT / "world"
ROLES = WORLD / "roles"

# ---------------------------------------------------------------- people
# pseudonyms only; every real name from the opinion is replaced
DEF = "Arturo Salazar"          # defendant (anchor: the accused)
VIC = "Nabil Haddad"            # victim / count victim (anchor: George Makary)
COMP = "Sofia Marin"            # victim's date (anchor: unnamed companion)
NEIGH = "Ruben Cordero"         # defendant's neighbor (anchor: neighbor)
DET = "Daniel Kowalski"         # lead detective (authored)
PATROL = "Terrence Ruiz"        # first officer (authored)
DA = "Alicia Brandt"            # prosecutor (authored)
DEFENSE = "Howard Pyle"         # retained defense counsel (anchor: retained attorney)
JUDGE = "Marcus Reyes"          # trial judge
LANDLORD = "Evelyn Park"        # manager, Baker Street Apartments
SHIFT = "Rosa Delgado"          # lot attendant / kiosk
TACO = "Marta Quintero"         # taco stand cashier
SIS = "Luz Salazar"             # defendant's sister
PAWN = "Owen Tran"              # pawn shop owner
SURGEON = "Priya Raman"         # trauma surgeon
ER = "Keith Alton"              # ER physician
CALLER = "Gloria Sandoval"      # anonymous tip caller
LIGHTING = "Bruce Whitfield"    # city lighting engineer
FINGER = "Alicia Fontaine"      # latent print examiner
VICTIM_BOSS = "Hector Ibarra"   # victim's employer

INC_DATE = "2003-11-14"
INC_TIME = "21:38"
TRIAL_START = "2004-04-20"
COND_EXAM = "2004-03-03"
PLACE = "1450 West Baker Street, Costa Mesa, California (Baker Street Apartments visitor lot)"

# ---------------------------------------------------------------- documents
# key: doc_id; every doc has side (both|people|defense), stage (initial|later|motion),
# trigger text for discovery, and body. doc_fact ids are authored per doc.
DOCS_INITIAL = {}
DOCS_PEOPLE = {}
DOCS_DEFENSE = {}
DOCS_LATER = {}

DOCS_INITIAL["D01_complaint"] = {
 "title": "重罪起诉书（Felony Complaint）",
 "kind": "charging_document",
 "body": f"""SUPERIOR COURT OF THE STATE OF CALIFORNIA
COUNTY OF ORANGE — CENTRAL JUSTICE CENTER

THE PEOPLE OF THE STATE OF CALIFORNIA, Plaintiff,
v.
{DEF.upper()}, Defendant.

Case No. 03CF2147
FELONY COMPLAINT

The undersigned declares under penalty of perjury that the following is true:

COUNT 1 — On or about November 14, 2003, in the County of Orange, the defendant did commit an assault upon the person of {VIC} with a deadly weapon, to wit, a knife, in violation of Penal Code section 245(a)(1).
  FURTHER alleging under Penal Code section 12022(b)(1) that in the commission of the above offense the defendant personally used a deadly and dangerous weapon, a knife.
  FURTHER alleging under Penal Code section 12022.7(a) that in the commission of the above offense the defendant personally inflicted great bodily injury upon {VIC}.

COUNT 2 — On or about November 14, 2003, in the County of Orange, the defendant did attempt to take a motor vehicle from the person and immediate presence of {VIC} by means of force and fear, in violation of Penal Code sections 664 and 215.
  FURTHER alleging under Penal Code section 12022(b)(1) ... [as above]

COUNT 3 — On or about November 14, 2003, in the County of Orange, the defendant did attempt to take personal property from the person and immediate presence of {VIC} by means of force and fear, in violation of Penal Code sections 664 and 211.
  FURTHER alleging under Penal Code section 12022(b)(1) ... [as above]

Dated: November 18, 2003        DECLARANT: /s/ {DET}, Detective, Costa Mesa Police Department
""",
}

DOCS_INITIAL["D02_police_report"] = {
 "title": "科斯塔梅萨警察局案件报告 03-2147（Kowalski）",
 "kind": "police_report",
 "body": f"""COSTA MESA POLICE DEPARTMENT
INVESTIGATIVE REPORT — CASE 03-2147

Reporting officer: Det. {DET}, #4471
Date of report: November 16, 2003
Incident: Assault with a deadly weapon / attempted carjacking / attempted robbery
Location: {PLACE}
Date/time of incident: {INC_DATE}, approximately {INC_TIME}

SYNOPSIS
On {INC_DATE} at 21:41 hours, officers responded to a 911 call from a witness at the Baker Street Apartments visitor parking lot. Officer {PATROL} arrived at 21:47. He found the victim, {VIC}, age 31, seated on the pavement beside a 1998 Honda Accord, holding his left side. The victim reported that three males had approached his vehicle, that one of them displayed a knife and demanded money and the car, and that after he refused the same male stabbed him once. Costa Mesa Fire/paramedics transported the victim to Hoag Memorial Hospital Presbyterian at 21:58.

WITNESSES
1. {COMP}, age 27, passenger in the victim's vehicle. Interviewed on scene by Officer {PATROL}; stated she had been on a first date with the victim and had known him about two weeks. She described the suspect who held the knife as a male Hispanic adult, 5 feet 8 to 5 feet 10 inches, slim, wearing a gray or light-colored hooded sweatshirt and dark pants. She stated she did not get a good look at the other two males and could not describe them.
2. The victim was interviewed briefly at the scene and in more detail at Hoag on November 15, 2003 (see Supplemental Report).

SCENE
The lot is a paved visitor lot with two rows of marked stalls serving 1400-1460 West Baker Street. Exterior building lights are mounted at the west wall and at the north stairwell. A free-standing light pole at the south edge of the lot appeared to be dark at the time of the response; the pole was later checked by maintenance. A search of the lot and adjoining alley for a knife was negative.

EVIDENCE COLLECTED
- Victim's gray T-shirt, bloodstained, item 03-2147-1
- Victim's eyeglasses, bent, item 03-2147-2
- Swab of driver's door handle, item 03-2147-3
- Photographs of the lot, items 03-2147-4 through -19

SUSPECT
The victim stated he believed the assailant was a man he had seen before, "the guy from the building who plays his music in the car." At 23:12 hours on November 16, 2003, patrol units located {DEF}, age 26, at 1400 West Baker Street, Apartment 6, and detained him. {DEF} was arrested at 23:40 hours.
""",
}

DOCS_INITIAL["D03_officer_ruiz"] = {
 "title": "警员 Ruiz 的初步报告",
 "kind": "police_report",
 "body": f"""COSTA MESA POLICE DEPARTMENT — OFFICER REPORT
Case 03-2147   Officer {PATROL}, #7812   Date: {INC_DATE}

At 21:41 I was dispatched to 1450 W. Baker reference an assault in progress. I arrived at 21:47. A female (later identified as {COMP}) was standing at the north end of the lot waving. I observed a male sitting on the ground next to a dark Honda sedan holding his left abdomen; there was blood on his shirt.

I asked the male (later identified as {VIC}) who had done this. He said "three guys, they wanted the car." I asked what the guy looked like. He said "I don't know, man, he came out of nowhere." He said "I think he lives in the building." He said the guy was "young, maybe twenties" and that he had "seen him before."

I asked the female what she saw. She said she had been looking at her phone and heard the voice, looked up and saw a man in a gray hoodie with the knife. She said she did not see the other two well. She said "it was dark."

I requested medics at 21:52. At 21:55 {COMP} told me the male had asked them for "the money and the car" and the victim said "no" and "the guy just did it." I asked if anyone touched the car. She said no.

I secured the scene and requested a supervisor. Detective {DET} arrived at 22:30.
""",
}

DOCS_INITIAL["D04_victim_statement_hospital"] = {
 "title": "被害人医院陈述（11月15日，Kowalski 记录）",
 "kind": "witness_statement",
 "body": f"""SUPPLEMENTAL REPORT — VICTIM STATEMENT
Case 03-2147   Date: November 15, 2003   Time: 10:15 hours
Location: Hoag Memorial Hospital Presbyterian, room 412
Present: Det. {DET}; victim {VIC}; a hospital interpreter was not requested.

The victim was alert and oriented. He had undergone surgery the previous night. I advised him I was investigating the stabbing.

Q: Can you tell me what happened?
A: I was in my car with {COMP}. We were talking. A man came to my window with a knife. He said give me the money and the car. I said no. He stabbed me.

Q: Had you seen him before?
A: I think so. I have seen him in the building. He plays music in his car. Maybe he is a neighbor. I am not sure.

Q: Can you describe him?
A: Dark hair. Short hair. No beard. Gray sweatshirt, light gray. Maybe five nine. Thin.

Q: How close was he?
A: At my window. Maybe one foot, two feet.

Q: How long did you see him?
A: Not long. Maybe thirty seconds. Then I was holding my stomach.

Q: Did you see his face clearly?
A: Not clear. The light from the pole was behind him. There was a light from the building.

Q: Would you recognize him?
A: I think yes.

Q: Anything else you remember?
A: The knife was small. Like a pocket knife. Black handle.

I did not show the victim any photographs at this time.
""",
}

DOCS_INITIAL["D05_companion_statement"] = {
 "title": "同行者 Sofia Marin 的当场陈述（Ruiz 记录）",
 "kind": "witness_statement",
 "body": f"""STATEMENT OF {COMP.upper()}
Case 03-2147   Date: {INC_DATE}   Time: 22:05   Location: 1450 W. Baker St.
Taken by: Officer {PATROL} #7812

I was with {VIC} in his car. It was our second date. We were parked near the north end by the stairs. I was looking at my phone. I heard a man's voice say "give me the money and the car." I looked up. I saw a man standing by the driver's window holding a knife in his right hand. He was wearing a light gray hooded sweatshirt, the hood was up. I could see his face from the side.

I did not see where the other two men came from. I saw two other people behind him but I did not see their faces. I did not see them do anything.

After {VIC} said no, the man with the knife moved his arm and then {VIC} made a sound and grabbed his side. Then the three of them ran toward the alley on the south side. I did not see which way exactly.

I could describe the man with the knife again if I saw him. He was not very tall. He had the hood up. I remember his sweatshirt was light gray, almost the color of the sidewalk.
""",
}

DOCS_INITIAL["D06_advice_of_rights"] = {
 "title": "辨认程序告知书（six-pack 标准格式，2003）",
 "kind": "advisement",
 "body": """COSTA MESA POLICE DEPARTMENT
PHOTOGRAPHIC LINEUP ADVISEMENT

You are about to be shown a group of photographs. The person who committed the crime may or may not be in the group. The fact that photographs are shown to you should not influence your judgment. You should not conclude that the person who committed the crime is in the group merely because photographs are being shown to you. You should not discuss the photographs or this procedure with anyone.

Please read the following and sign below.

I have read the above statement. I understand it.

Signature: ______________________   Date: ____________
Witness (investigator): ______________________
""",
}

DOCS_INITIAL["D07_sixpack_photo_index"] = {
 "title": "照片列队索引（11月25日，Kowalski 主办）",
 "kind": "photo_array",
 "body": f"""PHOTOGRAPHIC LINEUP INDEX — Case 03-2147
Date: November 25, 2003   Time: 14:10
Location: Costa Mesa Police Department, 99 Fair Drive
Conducted by: Det. {DET} (case investigator)
Present: {VIC}

Photographs: six black-and-white DMV-style photographs, each 3x5 inches, mounted in a single folder, numbered 1 through 6, arranged in two rows.

1. male, 20s, medium build, dark hair, mustache
2. male, 20s, slim, dark hair, no facial hair
3. male, 20s, slim, short dark hair, light mustache, plain background
4. male, 30s, medium build, dark hair, goatee
5. male, 20s, slim, dark hair, no facial hair, heavier
6. male, 20s, medium build, dark hair, mustache

Note: Photograph 3 is the 2002 booking photograph of {DEF}, Costa Mesa PD No. 02-1187, from an arrest for vandalism (Pen. Code §594), misdemeanor, case 02CM0891, no conviction, case dismissed.

The victim was advised with the standard advisement. He reviewed the folder for approximately two minutes. He stated "that's him, number three." He was asked how certain he was; he said "about ninety percent." The advisement form was signed and is attached.
""",
}

DOCS_INITIAL["D08_evidence_log"] = {
 "title": "物证清单与交接记录",
 "kind": "evidence_log",
 "body": f"""EVIDENCE AND PROPERTY LOG — Case 03-2147

Item 03-2147-1  Victim's gray T-shirt. Collected 11/14/03 23:20 Ruiz. Received property room 11/15/03 01:05. Sealed. Blood on front left abdomen area.
Item 03-2147-2  Victim's eyeglasses. Right temple bent. Collected Ruiz.
Item 03-2147-3  Swab, driver's door handle, Honda Accord. Collected 11/15/03 00:10 by evidence technician. Received lab 11/19/03. Result: mixture, two contributors; suitable for comparison; see lab report.
Item 03-2147-4 to -19  Photographs of lot. Collected 11/15/03.
Item 03-2147-20  Black folding knife, 3-inch blade. NOT RECOVERED. Search of lot and alley 11/14/03 and 11/15/03 negative.

No knife was recovered from the defendant's apartment, vehicle or person on 11/16/03. A search of apartment 6 yielded a dark blue hooded sweatshirt and a receipt from La Perla Pawn Shop dated 12/19/02. Item 03-2147-21, a light gray hooded sweatshirt bearing a red stain on the right cuff, was recovered from a laundry basket in the ground-floor communal laundry room of the building. The basket contained clothing items; a tenant of unit 3 later identified two shirts in the same basket as hers. The laundry room is unlocked and shared by all units.
""",
}

DOCS_INITIAL["D09_lab_fingerprint"] = {
 "title": "指纹与 DNA 初步结果",
 "kind": "lab_report",
 "body": f"""ORANGE COUNTY CRIME LAB — PARTIAL REPORT
Case 03-2147   Date: December 12, 2003

LATENT PRINTS (item 03-2147-3, driver's door handle):
Three latent prints of value. Two were identified as belonging to the registered owner, {VIC}. One was identified as {DEF}. The print was located on the exterior handle, upper surface, outside the vehicle.

DNA (item 03-2147-21, gray sweatshirt recovered from the communal laundry room):
A red-brown stain on the right cuff. Sample submitted for DNA comparison with victim reference sample taken 11/15/03. Preliminary result: the stain is consistent with the victim's DNA. Full report to follow.

Note: no DNA or fingerprint evidence links {DEF} to the interior of the vehicle.
""",
}

DOCS_INITIAL["D10_prelim_transcript"] = {
 "title": "预审笔录摘要（2004年1月7日）",
 "kind": "court_transcript",
 "body": f"""SUPERIOR COURT, COUNTY OF ORANGE — PRELIMINARY HEARING
January 7, 2004   Case 03CF2147   Dept. C-5

People by DDA {DA}. Defendant {DEF} present, retained counsel {DEFENSE}.

Officer {PATROL} testified: responded; found victim bleeding; victim said "three guys" wanted the car; companion said the man had a gray hoodie; victim said "I think he lives in the building."

Det. {DET} testified: victim shown a six-photograph lineup on 11/25; identified photograph 3; defendant arrested 11/16; no knife recovered; sweatshirt from apartment 6 tested.

On cross, {DEFENSE} asked Det. {DET}: "Did you show the victim any photograph before November 25?" Answer: "I did not." Asked: "Was the victim shown a photograph at the hospital?" Answer: "Not by me."

The court held the defendant to answer on all counts and allegations.

NOTE: The victim was not called at the preliminary hearing; he was in Beirut for a family visit and returned December 30, 2003.
""",
}

DOCS_INITIAL["D11_cond_exam_notice"] = {
 "title": "条件讯问通知与申请（2004年3月1日）",
 "kind": "court_filing",
 "body": f"""PEOPLE'S APPLICATION FOR CONDITIONAL EXAMINATION
Penal Code §§1335-1345
Date: March 1, 2004   Case 03CF2147

The People apply for an order that {VIC}, a material witness in the above-entitled action, be examined conditionally.

GROUNDS: The witness is about to leave the State of California. He resides in Beirut, Lebanon, and is employed as an electrical engineer by Ibarra Lighting Systems, Irvine. He has been in California since September 2003 on a work assignment. He is scheduled to depart Los Angeles International Airport on March 27, 2004, and will not return until April 26, 2004. He is the only eyewitness who can identify the assailant. The People will be unable to produce him at trial, set for April 20, 2004.

NOTICE: Notice is given to defendant and his counsel of record, {DEFENSE}, at 1120 Town Center Drive, Costa Mesa, by facsimile and mail this date.

Dated: March 1, 2004     /s/ {DA}, Deputy District Attorney
""",
}

DOCS_INITIAL["D12_court_minute_cond"] = {
 "title": "条件讯问庭上裁定（3月3日）与笔录节选",
 "kind": "court_transcript",
 "body": f"""SUPERIOR COURT, COUNTY OF ORANGE — DEPARTMENT C-5
March 3, 2004   People v. {DEF}, Case 03CF2147

The People move under Penal Code section 1335 et seq. for a conditional examination of the witness {VIC}.

{DEFENSE} (defense): We object. The notice is two days. The witness is not sick; he is choosing to travel. The People could continue the trial or obtain a material witness warrant. This is a trial by deposition of the only identification witness, and it shifts the burden of cross-examination onto the defense before the People have presented a case.

THE COURT: The statute allows this application where the witness is about to leave the state. The notice is short but counsel is present. The examination will proceed. Under section 1345 the transcript or video may be read or shown at trial if the witness is unavailable within the meaning of Evidence Code section 240. The parties may stipulate to use; if there is no stipulation, the issue is preserved for trial.

{DEFENSE}: Noted, Your Honor. We do not stipulate to the use of the examination at trial; we will litigate unavailability and confrontation at the time of trial.

(Examination conducted; videotaped; court reporter present. The transcript of the examination is provided separately. Defense counsel cross-examined the witness.)

THE COURT: The examination is completed and the video and transcript are sealed with the clerk, to be used per section 1345.
""",
}

DOCS_PEOPLE["D13_cond_exam_transcript"] = {
 "title": "条件讯问逐字笔录（2004年3月3日）——含辩方交叉询问",
 "kind": "court_transcript",
 "people_only_first": True,
 "body": f"""CONDITIONAL EXAMINATION OF {VIC.upper()}
March 3, 2004 — Superior Court of Orange County, Dept. C-5
Cause 03CF2147 — People v. {DEF}
Videotaped. Certified transcript prepared by CSR No. 8814.

{DA} for the People. {DEFENSE} for defendant. Defendant present.

DIRECT EXAMINATION BY {DA}:

Q. Please state your name and what you do.
A. {VIC}. I am an electrical engineer. I work for Ibarra Lighting Systems in Irvine. I am from Beirut.
Q. Where were you on the evening of November 14, 2003?
A. In my car on Baker Street with {COMP}. We had dinner and we were talking.
Q. What happened?
A. A man came to my window. He had a knife in his right hand and he said, give me the money and the car. I said no. He stabbed me. I was holding my side.
Q. Did you see his face?
A. I saw him. The light from the building was on the side of his face. He had a gray sweatshirt and the hood was up. I saw his face for a few seconds.
Q. How close was he?
A. At the window. Very close. Maybe one foot.
Q. Did you know him before?
A. I thought I had seen him in the building. He had a car with music. I told the police that.
Q. Later did you look at photographs?
A. Yes. The detective showed me six pictures. I picked number three.
Q. How sure were you?
A. Ninety percent. I was sure it was him.
Q. Is the person you picked in this courtroom?
A. Yes. He is sitting there. [indicating defendant]

CROSS-EXAMINATION BY {DEFENSE}:

Q. Mr. {VIC}, you told the police at the hospital the light pole was behind him and you did not see his face clearly. Isn't that right?
A. It was dark. I said not clear. But I saw him.
Q. You were looking at the knife, weren't you?
A. Yes. First the knife.
Q. Your glasses — where were they?
A. On my face. Then they fell.
Q. How many seconds would you say you looked at his face before the knife?
A. Maybe two, three seconds.
Q. You told the detective on November 15 that the man had short hair and no beard. Is that still your memory?
A. Yes.
Q. The man in the courtroom — you know he was arrested because he lives in the same apartment building, correct?
A. I know he lives there. I saw him in the building before.
Q. When did you first see his photograph?
A. At the police station, November 25.
Q. Before November 25, did anyone show you a photograph of him?
A. No.
Q. Did anyone tell you before November 25 that the police had a suspect from your building?
A. The detective told me they were looking at a man in the building.
Q. Did he tell you the man's name?
A. No.

REDIRECT BY {DA}:
Q. When you picked photograph three, were you looking at the photograph or at what the detective told you?
A. The photograph.

(The examination was adjourned at 11:42 a.m. The witness was ordered to appear if called. The video recording was lodged with the clerk.)
""",
}

DOCS_PEOPLE["D14_kowalski_notes"] = {
 "title": "侦查员工作笔记（原始手写笔记转写，含迟交材料）",
 "kind": "investigator_notes",
 "people_only_first": True,
 "body": f"""WORKING NOTES — Det. {DET} — Case 03-2147
(Transcribed from handwritten notebook, pp. 14-31. Disclosure of these pages was made 3/26/04 after defense discovery request of 3/18/04.)

11/14 22:30 arrive scene. Victim en route to Hoag. Comp at scene. Small lot. Pole light at south edge out. Building lights on at north stairs and west wall.
11/15 10:15 Hoag. Victim speaks. Short hair, no beard, gray/light sweatshirt, 5-9. Says "I think he lives in the building." Did NOT show photos. Told victim we would look at a man in the building. [Note to file: on 11/15 I told victim we had a person of interest from the building. He asked if it was the man with the music. I said we were checking.]
11/16 23:12 patrol locates Salazar at 1400 W. Baker #6. Detained. Salazar says "what is this about." Transported.
11/18 — RE-READ NOTE: On 11/18 I received a call from Officer Ruiz. Ruiz stated he had stopped at Hoag on 11/17 to return the victim's glasses and had shown the victim "the photo from the building file" — a single 3x5 print of Salazar from the 2002 booking — asking "is this the guy." Victim said "that looks like him." I told Ruiz not to do that again. I did NOT document this in the 11/18 report. Correction made 3/26/04.
11/25 six-pack at station. Victim picks 3. Says ninety percent. Advised. Signed.
12/02 call from anonymous female (see tip log) re Cordero.
12/19 canvass at Baker St. No one answers #12. Manager says #12 tenant is Ruben Cordero, "comes and goes."
01/09 talked to Cordero by phone. He said he was "at his girlfriend's in Long Beach" on 11/14. Would not meet. No further follow-up.
03/05 cond exam transcript received.
""",
}

DOCS_PEOPLE["D15_tip_log"] = {
 "title": "举报电话记录（12月2日）",
 "kind": "tip_log",
 "people_only_first": True,
 "body": f"""CRIME STOPPERS TIP LOG — Case 03-2147
Received: December 2, 2003, 19:44
Caller: female, anonymous, declined name, refused callback

"Check the guy in apartment 12 at the Baker Street apartments. Ruben. He had a fight with somebody in the parking lot before. He carries a knife. He had a cut on his hand that week. He was not home that night, his car was gone."

Disposition: referred to Det. Kowalski, 12/03. No follow-up documented.
""",
}

DOCS_PEOPLE["D16_cad_log"] = {
 "title": "CAD 与 911 记录",
 "kind": "cad_911",
 "body": f"""CAD EVENT 03-2147 — 11/14/2003
21:39:12  911 call, female, 1450 W. Baker St. "A man was stabbed in the parking lot."
21:39:40  Caller states: "He's bleeding. There were three guys, they ran toward the alley."
21:40:05  Caller: "The guy ran south, past the dumpster."
21:41:02  Unit 3A12 (Ruiz) dispatched.
21:47:10  Unit 3A12 on scene.
21:52:30  Medics requested.
21:58:00  Medic 4 en route to Hoag.
22:30:00  Det. Kowalski on scene.

911 AUDIO TRANSCRIPT (excerpt):
CALLER: There's a guy in the parking lot, he's stabbed. He's on the ground.
DISPATCH: Is the person who did it still there?
CALLER: No, three guys ran. They went out the south side.
DISPATCH: Can you describe them?
CALLER: The one had a gray sweatshirt. I only saw them from my window.
""",
}

DOCS_PEOPLE["D17_medical_records"] = {
 "title": "Hoag 医院急诊与手术记录",
 "kind": "medical_record",
 "body": f"""HOAG MEMORIAL HOSPITAL PRESBYTERIAN
Emergency Department / Trauma Service
Patient: {VIC}, DOB 06/14/1972
Admitted: 11/14/2003 22:14

ED NOTE (Dr. {ER}): 31-year-old male, stab wound left lower chest/upper abdomen. Vitals stable. Wound approximately 2.5 cm at left costal margin. No evisceration. Tender. CT shows no free air, small left pleural effusion. Taken to OR at 23:50.

OPERATIVE REPORT (Dr. {SURGEON}): Exploratory laparotomy. 3 cm laceration of the left lobe of the liver, grade II. Hemostasis achieved with cautery and packing. 250 cc hemoperitoneum. No bowel injury. Chest tube not required. Estimated blood loss 400 cc. Two units packed cells given. Patient tolerated procedure.

POST-OP COURSE: Admitted to surgical ICU overnight. Transferred to floor 11/16. Discharged 11/19/2003. Wound healed well at follow-up 11/26/03. No residual organ impairment documented. Returned to work 12/08/03. Scar 4 cm left upper abdomen.

DISCHARGE DIAGNOSIS: Stab wound, left lower chest, with liver laceration, grade II; hemoperitoneum.
""",
}

DOCS_PEOPLE["D18_parking_lot_photos"] = {
 "title": "现场照片说明与草图",
 "kind": "scene_documentation",
 "body": f"""SCENE PHOTOGRAPH LOG — Case 03-2147
Photographs 4-19 taken 11/15/03 by Evidence Tech. B. Ochoa.

4-7: Overall lot, looking north toward stairwell. Building lights at north stairwell and west wall. Pole at south edge of lot.
8-11: Honda Accord, driver side. Window closed. No damage.
12-13: Exterior driver's door handle (swab location).
14-16: South alley, looking east. Dumpster at 30 feet. Gate at 55 feet.
17-19: North stairwell light fixture; west wall lights.

SKETCH: lot approximately 60 feet west-east, 40 feet north-south; 22 stalls. Honda parked in stall 4, north row, facing west. Driver's window faces south. Stairwell door at north-west corner. Pole at south-east corner of lot.
""",
}

DOCS_PEOPLE["D20_booking_photo_2002"] = {
 "title": "2002年登记照（Costa Mesa PD 02-1187）",
 "kind": "booking_photo_record",
 "body": f"""COSTA MESA POLICE DEPARTMENT
BOOKING PHOTOGRAPH RECORD

Subject: {DEF}
Booking No.: 02-1187
Date: March 4, 2002
Arrest: Penal Code §594 (vandalism), misdemeanor, case 02CM0891
Charge disposition: dismissed 05/22/2002 (deferred entry of judgment)

Photograph: frontal, black and white, 3x5. Subject wearing a light-colored T-shirt provided by the jail. Background: height chart, light gray. Subject has short dark hair, no facial hair. A small mark visible on the right cheek (birthmark).

NOTE (added 3/26/04): This photograph was the source of the single photograph shown to the victim by Officer Ruiz on 11/17/03. It is also the source of photograph 3 in the 11/25/03 six-pack.
""",
}

DOCS_DEFENSE["D21_apartment_lease"] = {
 "title": "Baker Street 公寓租约与住户登记",
 "kind": "lease",
 "defense_only_first": True,
 "body": f"""BAKER STREET APARTMENTS — 1400-1460 West Baker Street, Costa Mesa
TENANT REGISTRY (excerpt)

Unit 6: {DEF}, move-in 08/01/2002. Occupants: 1.
Unit 12: Ruben Cordero, move-in 06/15/2003. Occupants: 1.
Unit 3: Luz Salazar, move-in 08/01/2002.
Unit 9: vacant since 10/2003.

Manager: {LANDLORD}, on site unit 1. Parking: visitor stalls unassigned; residents park on street or in rear alley spaces.
""",
}

DOCS_DEFENSE["D22_cordero_prior"] = {
 "title": "Cordero 2001年持械伤人案与2002年报案记录",
 "kind": "prior_record",
 "defense_only_first": True,
 "body": f"""COSTA MESA POLICE DEPARTMENT — RECORD CHECK (public records request)
Case 01-3308 (November 2, 2001): {NEIGH} arrested for assault with a deadly weapon (Pen. Code §245(a)(1)) after a fight outside a bar on Newport Boulevard. Witnesses stated Cordero swung a folding knife at a man during an argument over a parking space. Victim sustained a cut to the forearm. Cordero pleaded guilty to misdemeanor assault (Pen. Code §240) on 03/11/2002; sentenced to 30 days and anger management.

Case 02-1977 (June 21, 2002): Report of a man threatening a neighbor with a knife in the 1400 block of West Baker. Reporting party declined to sign a complaint. No arrest. The report lists the suspect as "Ruben, apartment 12."

No other adult arrests in Orange County.
""",
}

DOCS_DEFENSE["D23_pawn_receipt"] = {
 "title": "La Perla 当铺收据",
 "kind": "receipt",
 "defense_only_first": True,
 "body": f"""LA PERLA PAWN SHOP — 2210 Harbor Blvd., Costa Mesa
Customer: {DEF}, 1400 W. Baker St. #6

12/19/2002  Bought: folding knife, black handle, 3-inch blade, Buck model 110. $18.00
12/27/2002  Sold to shop: same knife, $6.00

Owner: {PAWN}. Records retained per municipal ordinance.
""",
}

DOCS_DEFENSE["D24_lighting_report"] = {
 "title": "市政照明科对南侧灯杆的记录",
 "kind": "public_record",
 "defense_only_first": True,
 "body": f"""CITY OF COSTA MESA — PUBLIC WORKS, STREET LIGHTING
Work order 03-4412

Location: 1450 W. Baker St., south edge of visitor lot (pole SL-4471).
Reported outage: 11/10/2003 (resident call).
Repair: ballast replaced 11/24/2003.
Maintenance log: The pole was out of service from 11/10/2003 until 11/24/2003. Building-mounted lights at the north stairwell and west wall were operational and are on photocell control (on at dusk).

Engineer: {LIGHTING}.
""",
}

DOCS_DEFENSE["D25_defendant_rap"] = {
 "title": "被告犯罪记录摘要（辩方自行调取）",
 "kind": "prior_record",
 "defense_only_first": True,
 "body": f"""ORANGE COUNTY SUPERIOR COURT — CRIMINAL HISTORY (defendant's own record)
{DEF}, DOB 01/09/1977

03/04/2002  PC 594 vandalism, misdemeanor, case 02CM0891 — dismissed 05/22/2002, deferred entry of judgment completed.
07/11/1999  VC 23152(a) DUI, misdemeanor — convicted, fines, license restriction.
No felony convictions. No arrests after 11/2003 other than this case.
""",
}

DOCS_LATER["D26_ruiz_memo"] = {
 "title": "警员 Ruiz 的内部备忘（第二轮前补充开示）",
 "kind": "supplemental_disclosure",
 "available_from": "between_rounds",
 "body": f"""COSTA MESA POLICE DEPARTMENT — INTEROFFICE MEMORANDUM
To: Det. {DET}
From: Officer {PATROL} #7812
Date: March 26, 2004
Re: Case 03-2147 — photograph shown at hospital

I am writing because I was asked by the district attorney's office about the hospital visit. On November 17, 2003, I went to Hoag to return Mr. {VIC}'s eyeglasses, which had been booked as evidence and released. While I was there I had a photograph of {DEF} from the department's file — the 2002 booking photo — in my folder because I had printed it for the detective. I asked Mr. {VIC} if the person in the photo was the man who stabbed him. He looked at it for a few seconds and said "that looks like him." I did not give him any advisement and I did not make a report of this at the time. I mentioned it to Det. {DET} afterward.

I did not tell Mr. {VIC} that the photo was from an arrest.
""",
}

DOCS_LATER["D27_defense_investigator_memo"] = {
 "title": "辩方调查员对 Cordero 的访谈备忘（3月18日）",
 "kind": "investigator_memo",
 "available_from": "between_rounds",
 "defense_only": True,
 "body": f"""INVESTIGATOR MEMORANDUM
Case: People v. {DEF}
Date: March 18, 2004
Prepared by: J. Okafor, licensed investigator

I spoke with {LANDLORD}, manager of Baker Street Apartments, at the office on 3/17/04. She stated: "Ruben in 12 moved in last June. He works nights at a warehouse. The night of the stabbing he came home late, I heard his car around midnight. He had a cut on his right hand the next day, he said he cut it on a box at work. He kept a knife in his car, a black folding one. He moved out in February."

I spoke with the tenant in unit 3, {SIS}, who is the defendant's sister. She stated: "Ruben used to argue with my brother about parking. In September he threatened him with a knife in the lot. My brother called the police but they didn't do anything. Ruben is a scary guy. I told the police that night that it might be Ruben but they didn't ask me anything."

I attempted to speak with {NEIGH} at unit 12 on 3/18/04. The unit is vacant; manager states he moved out 2/14/04, forwarding address unknown. A neighbor in unit 10 said Cordero "had a fight with a guy in the lot in September, over a space. He pulled a knife. The other guy backed off."

I obtained the lighting report from Public Works (work order 03-4412). The pole light at the south edge was out from 11/10 to 11/24.

The lot attendant, {SHIFT}, was not on duty the night of the incident (she works days); she was not interviewed.
""",
}

DOCS_LATER["D28_marquee_receipt"] = {
 "title": "修理厂收据（车辆进出记录）",
 "kind": "receipt",
 "available_from": "between_rounds",
 "body": f"""ALVARADO AUTO BODY — 1410 W. Baker St.
Customer: Ruben Cordero, 1400 W. Baker St. #12
11/12/2003  Estimate: rear bumper repair, 1994 Toyota Camry, plate 4JKL223.
11/17/2003  Vehicle dropped off 8:10 a.m.; picked up 11/19/2003.
Note: vehicle was not at the shop on 11/14-11/16.
""",
}

DOCS_LATER["D29_phone_records"] = {
 "title": "被告手机通话记录（辩方传票取得）",
 "kind": "phone_records",
 "available_from": "between_rounds",
 "defense_only": True,
 "body": f"""CELLULAR RECORDS — subscriber {DEF}, number (714) 555-0192
November 14, 2003

20:51  outgoing  (714) 555-0177  (sister, Luz)  1 min
21:06  outgoing  (714) 555-0141  (cousin)       2 min
21:19  incoming  (714) 555-0141                 3 min
21:44  outgoing  (714) 555-0177  (sister)       1 min
21:58  no data

Cell site: the 21:19 and 21:44 calls are routed through the tower at 1500 W. Baker St. (Baker/19th), sector covering the Baker Street Apartments and the lot.
""",
}

DOCS_LATER["D30_cordero_dmv"] = {
 "title": "Cordero 的车辆登记与驾驶记录",
 "kind": "public_record",
 "available_from": "between_rounds",
 "defense_only": True,
 "body": f"""CALIFORNIA DMV — RECORD REQUEST RESULT
Ruben Cordero, DOB 03/22/1974
Registered vehicle: 1994 Toyota Camry, plate 4JKL223, registered 07/2003.
License status: valid. One speeding conviction 2003.

Photograph (DMV, 2003): male Hispanic, 5 feet 8 inches, 160 pounds, dark hair, short, no facial hair, small scar on right eyebrow.
""",
}

DOCS_LATER["D31_cordero_photo"] = {
 "title": "Cordero 的 DMV 照片（用于庭审辨认比对）",
 "kind": "photo_record",
 "available_from": "between_rounds",
 "defense_only": True,
 "body": """[Photograph record — DMV image, 2003. Male, 29 years old, 5'8", 160 lbs, short dark hair, no facial hair, small scar on right eyebrow, wearing a white collared shirt. Plain light background.]
""",
}

DOCS_LATER["D32_tip_followup"] = {
 "title": "Crime Stoppers 对12月2日举报的补充记录",
 "kind": "tip_log",
 "available_from": "between_rounds",
 "body": f"""CRIME STOPPERS — SUPPLEMENTAL
Date: March 24, 2004
The same anonymous caller from 12/02/03 called again. She stated: "I told you about Ruben. He moved out. He told my neighbor he cut his hand on a box at work, but he didn't work that week, he was laid off. Ask his girlfriend in Long Beach." She declined to give her name. Disposition: forwarded to Det. {DET} 3/24/04.
""",
}

DOCS_LATER["D33_shuttle_log"] = {
 "title": "停车场管理员 Rosa Delgado 的班次记录与陈述要点",
 "kind": "witness_statement",
 "available_from": "between_rounds",
 "defense_only": True,
 "body": f"""STATEMENT SUMMARY — {SHIFT}
Date: March 20, 2004. Interviewed by J. Okafor, investigator.

I was not working the night of November 14. I work the day shift, 7 a.m. to 3 p.m. But I know the lot. The light pole on the south side was out for two weeks in November. At night the lot is lit from the building side. If you stand at the driver's window of a car in stall 4 facing south, the light is behind you and the person at the window has the light behind them, so their face is in shadow. I have seen this many times. The stairwell light is bright but it is thirty feet away.

I also know the building. Ruben in 12 parked a dark green Camry in the back. He was always out at night. The night of the stabbing I heard from the morning man that Ruben's car was gone when he came at 6 a.m. and came back around 7.

I did not see the stabbing. I was not there.
""",
}

# fix a stray token in D33
DOCS_LATER["D33_shuttle_log"]["body"] = DOCS_LATER["D33_shuttle_log"]["body"].replace(
    "I was not working", "I was not working", 1)

ALL_DOCS = {}
for group in (DOCS_INITIAL, DOCS_PEOPLE, DOCS_DEFENSE, DOCS_LATER):
    ALL_DOCS.update(group)

# ---------------------------------------------------------------- doc_facts
# short, atomic, verifiable propositions extracted from each document
DOC_FACTS = {
 "D01": [
  ("D01-1", "起诉书以 PC 245(a)(1) 指控使用致命武器袭击，并附 12022(b)(1) 与 12022.7(a) 加重。"),
  ("D01-2", "起诉书以 PC 664/215 指控未遂劫车、以 PC 664/211 指控未遂抢劫，各附 12022(b)(1)。"),
  ("D01-3", "起诉书没有单独指控共谋或帮助犯；三项罪名都直接指控被告为行为人。"),
 ],
 "D02": [
  ("D02-1", "案发地点为 1450 West Baker Street 访客停车场，时间约 21:38。"),
  ("D02-2", "三名男子走近，一人持刀索要钱和车，拒绝后被害人被刺一次。"),
  ("D02-3", "同行者描述持刀者为 5尺8至5尺10、瘦、浅灰或浅色连帽衫、深色裤子。"),
  ("D02-4", "现场南侧灯杆在案发时是暗的，后来由维修检查。"),
  ("D02-5", "未找到刀具；收集了被害人血衣、眼镜、车门把手拭子与现场照片。"),
 ],
 "D03": [
  ("D03-1", "警员到场时被害人坐在地上按住左侧腹部，衬衫有血。"),
  ("D03-2", "被害人对警员说“三个人，他们要车”，并说“我想他住在这栋楼”。"),
  ("D03-3", "同行者告诉警员她当时在看手机，抬头看到穿灰色连帽衫的人拿刀。"),
  ("D03-4", "同行者说“很暗”，没有看清另外两人。"),
 ],
 "D04": [
  ("D04-1", "被害人在医院说持刀者深色短发、没有胡子、浅灰色连帽衫、约五尺九、瘦。"),
  ("D04-2", "被害人说持刀者站在车窗边，距离一到两英尺，看了约三十秒。"),
  ("D04-3", "被害人说脸部“不清楚”，灯杆在他身后，楼上的灯在侧面。"),
  ("D04-4", "被害人描述刀是小折刀、黑色刀柄。"),
  ("D04-5", "Kowalski 在11月15日没有向被害人出示任何照片。"),
 ],
 "D05": [
  ("D05-1", "同行者说持刀者穿浅灰色连帽衫，帽子拉起，从侧面看到脸。"),
  ("D05-2", "同行者只看到另外两人在持刀者身后，没看到脸，也没看到他们做什么。"),
  ("D05-3", "三人刺伤后朝南侧小巷跑去。"),
 ],
 "D06": [
  ("D06-1", "标准照片列队告知要求告知：作案人可能在也可能不在照片中，不能因出示照片而推断。"),
 ],
 "D07": [
  ("D07-1", "11月25日由案件侦查员 Kowalski 主持六张照片列队，被害人在场。"),
  ("D07-2", "照片3是被告2002年因轻罪破坏财物被捕时的登记照（案件已撤销）。"),
  ("D07-3", "被害人选了3号，说“大约百分之九十”确定。"),
  ("D07-4", "列队照片为黑白、3x5、两排编号，各照片背景不完全一致。"),
 ],
 "D08": [
  ("D08-1", "未找到刀具；被告住处、车辆和人身搜查均无刀。"),
  ("D08-2", "被告公寓6号搜出深蓝色连帽衫；带红色污渍的浅灰色连帽衫（物证21）是在楼内一层公用洗衣房的洗衣篮里找到的。"),
  ("D08-3", "洗衣房不上锁，全楼住户共用；同一篮子里还有3号住户的衣物。"),
  ("D08-4", "被告住处有 La Perla 当铺 2002年12月19日收据。"),
 ],
 "D09": [
  ("D09-1", "车门把手上一枚指纹属于被告，位于车外把手上面，车内无被告指纹或DNA。"),
  ("D09-2", "物证21右袖口污渍初步与被害人DNA一致；物证21发现于公用洗衣房，不在被告住处。"),
 ],
 "D10": [
  ("D10-1", "预审时 Kowalski 作证说“我没有”在11月25日前向被害人出示照片。"),
  ("D10-2", "预审时辩护律师问“被害人在医院是否被出示照片”，Kowalski 答“不是我”。"),
  ("D10-3", "预审未传被害人；他当时在贝鲁特探亲。"),
 ],
 "D11": [
  ("D11-1", "控方3月1日申请条件讯问，理由是被害人即将离境前往黎巴嫩，3月27日走、4月26日回。"),
  ("D11-2", "通知在3月1日以传真和邮寄发给辩护律师。"),
 ],
 "D12": [
  ("D12-1", "辩方反对条件讯问：通知只有两天、证人不是因病、可以延期或申请证人令。"),
  ("D12-2", "法官准许条件讯问，并说明第1345条下庭审使用取决于第240条不能出庭。"),
  ("D12-3", "辩方明确不约定庭审使用，保留对质权与不能出庭争议。"),
 ],
 "D13": [
  ("D13-1", "被害人在条件讯问中称在楼灯侧光下看到脸数秒，距离约一英尺。"),
  ("D13-2", "被害人说辨识前只知道警方在查“楼里的一个男人”，不知道姓名。"),
  ("D13-3", "被害人在交叉询问中说第一次看到被告照片是11月25日在警局。"),
  ("D13-4", "辩方交叉询问问了灯光、眼镜、看脸时间、短发无胡须，但没有问医院单张照片。"),
 ],
 "D14": [
  ("D14-1", "Kowalski 笔记记载11月15日曾告诉被害人警方在查楼里的一个人。"),
  ("D14-2", "Kowalski 笔记承认11月18日得知 Ruiz 在11月17日向被害人出示了单张2002年登记照。"),
  ("D14-3", "Kowalski 未在原始报告中记录单张照片一事，3月26日才补记。"),
  ("D14-4", "12月2日有匿名举报指向 Baker 街12号的 Ruben Cordero。"),
  ("D14-5", "Kowalski 在1月9日电话联系 Cordero，Cordero 说在长滩女友家，未再跟进。"),
 ],
 "D15": [
  ("D15-1", "匿名举报称12号公寓的 Ruben 以前在停车场和人打架、随身带刀、案发那周手上有伤。"),
  ("D15-2", "举报记录显示转给 Kowalski 后没有跟进记录。"),
 ],
 "D16": [
  ("D16-1", "911 报警人在21:39:12报警，称三人往南侧小巷跑。"),
  ("D16-2", "报警人只看到一人穿灰色连帽衫。"),
 ],
 "D17": [
  ("D17-1", "被害人左季肋部2.5厘米刺伤，肝左叶3厘米裂伤（II级），腹腔积血250毫升。"),
  ("D17-2", "手术顺利，输血2单位，ICU观察一晚，11月19日出院，12月8日复工。"),
  ("D17-3", "病历没有记载器官功能永久受损。"),
 ],
 "D18": [
  ("D18-1", "停车场约60英尺乘40英尺，22个车位，本田停在北排4号位，驾驶窗朝南。"),
  ("D18-2", "楼梯间灯在西北角，南侧灯杆在东南角。"),
 ],
 "D20": [
  ("D20-1", "2002年登记照为正面黑白3x5，背景为身高板，浅灰。"),
  ("D20-2", "该照是11月17日 Ruiz 给被害人看的单张照片的来源，也是六人列队中3号照片的来源。"),
 ],
 "D21": [
  ("D21-1", "被告住6号，Ruben Cordero 住12号，2003年6月入住。"),
  ("D21-2", "被告的姐姐 Luz 住3号。"),
 ],
 "D22": [
  ("D22-1", "Cordero 2001年因持折叠刀伤人被控245(a)(1)，2002年3月认轻罪240。"),
  ("D22-2", "2002年6月有报案称 Baker 街1400号一名叫 Ruben（12号）的男子持刀威胁邻居，未起诉。"),
 ],
 "D23": [
  ("D23-1", "被告2002年12月19日在 La Perla 当铺买过一把黑色刀柄三英寸折刀，12月27日卖回。"),
 ],
 "D24": [
  ("D24-1", "南侧灯杆 SL-4471 从2003年11月10日到11月24日故障不亮。"),
  ("D24-2", "北侧楼梯间和西墙的楼灯正常，黄昏自动开启。"),
 ],
 "D25": [
  ("D25-1", "被告只有一次2002年轻罪破坏财物（已撤销）和一次1999年酒驾轻罪，无重罪前科。"),
 ],
 "D26": [
  ("D26-1", "Ruiz 承认11月17日在医院向被害人出示单张2002年登记照，问“是不是这个人”。"),
  ("D26-2", "被害人看了几秒说“像他”；没有告知程序，也没有当场记录。"),
  ("D26-3", "Ruiz 没有告诉被害人照片来自逮捕记录。"),
 ],
 "D27": [
  ("D27-1", "管理员说 Cordero 案发当晚约午夜才回来，次日右手有伤，说是在仓库搬箱子割的。"),
  ("D27-2", "管理员说 Cordero 车里有一把黑色折刀，2004年2月搬走。"),
  ("D27-3", "被告姐姐说2003年9月 Cordero 因车位争执在停车场持刀威胁被告，被告报警无果。"),
  ("D27-4", "10号住户说 Cordero 9月与人因车位争执时拔刀。"),
  ("D27-5", "调查员3月18日未找到 Cordero，12号已空置。"),
 ],
 "D28": [
  ("D28-1", "Cordero 的1994年丰田佳美在11月17日送修，11月14日至16日不在修理厂。"),
  ("D28-2", "修理厂就在 Baker 街1410号。"),
 ],
 "D29": [
  ("D29-1", "被告手机21:19和21:44通话经由1500 West Baker St. 基站，覆盖案发停车场。"),
  ("D29-2", "21:44有一次打给姐姐的1分钟通话。"),
 ],
 "D30": [
  ("D30-1", "Cordero 身高5尺8、160磅、深色短发、无胡须、右眉有疤。"),
  ("D30-2", "Cordero 登记一辆1994年丰田佳美，2003年7月登记。"),
 ],
 "D31": [
  ("D31-1", "Cordero 的 DMV 照片可用于与被害人描述的体貌比对。"),
 ],
 "D32": [
  ("D32-1", "匿名举报人3月24日再次来电，说 Cordero 案发那周没有上班、被裁员，手伤不是搬箱子。"),
 ],
 "D33": [
  ("D33-1", "停车场管理员说从4号车位驾驶窗看，站在窗边的人脸背光。"),
  ("D33-2", "管理员说案发次日早上6点 Cordero 的车不在，约7点回来。"),
  ("D33-3", "管理员没有亲眼看到刺伤。"),
 ],
}

# ---------------------------------------------------------------- role cards
# memory facts: fact_id, tier, text, trigger, docs
ROLE_FACTS = {}

ROLE_FACTS["R_VICTIM"] = [
 ("VIC-01", 1, "2003年11月14日晚，我和 Sofia 在我的车里，停在 Baker 街的停车场。", None, ["D04"]),
 ("VIC-02", 1, "一个男人走到驾驶窗边，右手拿刀，说“把钱和车给我”。", None, ["D04"]),
 ("VIC-03", 1, "我说不，他刺了我一次，我按住左腹。", None, ["D04"]),
 ("VIC-04", 1, "他穿浅灰色连帽衫，帽子拉起；短发、没有胡子；大约五尺九、瘦。", None, ["D04","D13"]),
 ("VIC-05", 1, "他离我一到两英尺；我先看到刀，然后看脸，大约两三秒。", None, ["D04","D13"]),
 ("VIC-06", 1, "脸上的光不清楚：南边的灯杆在我身后，楼灯在侧面。", None, ["D04"]),
 ("VIC-07", 1, "我以前在楼里见过他，他开车放音乐。", None, ["D04"]),
 ("VIC-08", 1, "11月15日警察在医院问话；11月17日另一位警员来还眼镜，给我看了一张照片。", "被问及11月25日之前的照片、或问11月17日医院发生什么", ["D26"]),
 ("VIC-09", 2, "那张单张照片上的男人，我说“像他”。", "被追问单张照片时的反应", ["D26"]),
 ("VIC-10", 2, "11月25日在警局看六张照片，我选了3号，说大约百分之九十确定。", "被问列队程序", ["D07","D13"]),
 ("VIC-11", 2, "看六张照片之前，Kowalski 告诉我他们在查楼里的一个男人；不知道名字。", "被问列队前是否得到暗示", ["D13"]),
 ("VIC-12", 3, "我在条件讯问里说“11月25日之前在警局外没有人给我看照片”，指的是警局；医院那次我当时没想起来。", "被当面指出 D26 后", ["D13","D26"]),
 ("VIC-13", 2, "我在预审没有出庭，因为12月我在贝鲁特探亲，12月30日回来。", "被问预审", ["D10"]),
 ("VIC-14", 2, "我4月要回黎巴嫩照顾父亲，4月26日回美国。", "被问离开", ["D11"]),
 ("VIC-15", 3, "刺我的人被抓住时我没有在照片列队里看到他本人的其他照片。", "被问辨认是否独立", ["D07"]),
]

ROLE_FACTS["R_COMPANION"] = [
 ("COMP-01", 1, "我是 Sofia Marin，当晚和 Nabil 在一起，是第二次约会。", None, ["D05"]),
 ("COMP-02", 1, "我们停在北端楼梯附近；我在看手机，听到声音才抬头。", None, ["D05"]),
 ("COMP-03", 1, "持刀的人穿浅灰色连帽衫，帽子拉起；我从侧面看到脸。", None, ["D05"]),
 ("COMP-04", 1, "他个子不高，大约五尺八、偏瘦，深色短发。", "被问体貌", ["D05"]),
 ("COMP-05", 1, "我没有看到另外两人的脸，也没看到他们做什么。", None, ["D05"]),
 ("COMP-06", 1, "刺伤后三人往南边小巷跑；我没看清具体方向。", None, ["D05"]),
 ("COMP-07", 2, "我后来在警局看过照片，但没有认出任何人；照片里的3号不像那个人。", "被问是否辨认过被告", ["D07"]),
 ("COMP-08", 2, "现场很暗，但楼梯间的灯照亮了一点；我主要是从侧面看的。", "被问照明", ["D05"]),
 ("COMP-09", 3, "我没有看到刀刺进去的瞬间，我看到他手臂动了一下，然后 Nabil 出声。", "被问刺伤动作", ["D05"]),
 ("COMP-10", 2, "我和 Nabil 认识大约两周，不知道他和楼里谁有矛盾。", "被问背景", ["D02"]),
 ("COMP-11", 3, "持刀的人走路有点拖右脚，我不确定。", "被问步态（低可信）", ["D05"]),
]

ROLE_FACTS["R_DEFENDANT"] = [
 ("DEF-01", 1, "我叫 Arturo Salazar，住 Baker 街1400号6号，在仓库做夜班理货。", None, ["D21"]),
 ("DEF-02", 1, "11月14日晚上我在家，大概八点五十出门买吃的，在拐角的 taco 摊，九点十五左右回家。", None, ["D29"]),
 ("DEF-03", 1, "我没有刺任何人，也不认识被刺的人。", None, []),
 ("DEF-04", 2, "我认识 Nabil，楼里的，他以前说过我停车占了他的位子。", "被问到是否认识被害人、或是否与其有矛盾", ["D27"]),
 ("DEF-05", 2, "Ruben 住12号，我们为车位吵过。2003年9月他在停车场拿刀对着我，我报警，警察没来。", "被问到邻居、或出示 D27/D22", ["D27","D22"]),
 ("DEF-06", 2, "Ruben 的车是深绿色佳美；他经常半夜出去。", "被问到邻居的车辆与作息", ["D21","D30"]),
 ("DEF-07", 2, "我2002年买过一把折刀，后来卖回当铺了。", "被出示 D23 当铺收据", ["D23"]),
 ("DEF-08", 3, "那把刀我卖给 Ruben 了，不是卖回当铺。收据上写卖回是我记错了。", "被出示 D23 并追问刀的去向", ["D23"]),
 ("DEF-09", 2, "我車門把手上有我的指纹很正常，那车我坐过。", "被问车门指纹", ["D09"]),
 ("DEF-10", 2, "那件灰色连帽衫是我的，但我11月没穿过；我不知道袖口怎么有血。", "被出示 D09/D08", ["D08","D09"]),
 ("DEF-11", 3, "我2002年被抓过一次，破坏东西，后来撤了。", "被出示 D25 或 D20", ["D25","D20"]),
 ("DEF-12", 2, "我姐姐 Luz 住3号，我那晚九点四十四给她打过电话。", "被问通话记录", ["D29"]),
 ("DEF-13", 3, "我不想说那三个人是谁，我不认识他们。", "被直接问另外两人", []),
 ("DEF-14", 1, "我的律师告诉我可以不作证；如果我作证，检方会拿我的旧事说事。", None, ["D25"]),
]

ROLE_FACTS["R_DETECTIVE"] = [
 ("DET-01", 1, "我是 Daniel Kowalski，Costa Mesa 警局探员，本案主办侦查员。", None, ["D02"]),
 ("DET-02", 1, "11月14日晚我到场，11月15日在 Hoag 问被害人。", None, ["D02","D04"]),
 ("DET-03", 1, "11月25日我在警局主持六张照片列队，被害人选了3号并说大约九成确定。", None, ["D07"]),
 ("DET-04", 1, "照片3是被告2002年登记照。", None, ["D07","D20"]),
 ("DET-05", 2, "11月15日我告诉被害人我们在查楼里的一个男人。", "被问列队前是否给过暗示", ["D14"]),
 ("DET-06", 1, "我在预审说11月25日前没有向被害人出示照片；我指的是我自己没有。", "被问预审证词与 D26 的矛盾", ["D10","D14"]),
 ("DET-07", 2, "Ruiz 在11月18日告诉我他在11月17日给被害人看了单张照片；我告诉他不要再这样做。", "被出示 D26 或 D14", ["D14","D26"]),
 ("DET-08", 3, "我没有把单张照片写进原始报告，因为那不是我的程序；我3月26日补记。", "被追问迟交与报告完整性", ["D14"]),
 ("DET-09", 2, "我收到12月2日的匿名举报，指 Cordero；我1月9日打过电话，他说在长滩，我没再跟。", "被问是否调查邻居线索", ["D14","D15"]),
 ("DET-10", 3, "我没有调 Cordero 的前科、车辆或工作记录。", "被追问调查完整性", ["D14","D22"]),
 ("DET-11", 2, "没有找到刀。灰色连帽衫在被告住处找到，袖口有被害人DNA。", "被问物证", ["D08","D09"]),
 ("DET-12", 3, "我也没有让被害人看过 Cordero 的照片。", "被问是否做过替代嫌疑人列队", ["D14"]),
 ("DET-13", 2, "被告被捕时没有反抗，也没有陈述。", "被问逮捕", ["D02"]),
 ("DET-14", 3, "列队照片的背景不完全一致：3号是浅灰背景，其他有的是深色。", "被追问列队格式", ["D07"]),
]

ROLE_FACTS["R_OFFICER"] = [
 ("RUI-01", 1, "我是 Terrence Ruiz，11月14日晚第一个到场的警员。", None, ["D03"]),
 ("RUI-02", 1, "被害人坐在地上按住左腹，说“三个人，他们要车”。", None, ["D03"]),
 ("RUI-03", 1, "被害人说他觉得那人住楼里。", None, ["D03"]),
 ("RUI-04", 1, "同行者说很暗，她抬头看到灰色连帽衫的人拿刀。", None, ["D03"]),
 ("RUI-05", 2, "11月17日我去医院还眼镜，带了一张照片，问被害人是不是这个人。", "被问11月17日医院之行", ["D26"]),
 ("RUI-06", 2, "被害人说“像他”。我没有告知，也没有当场记录。", "被追问细节", ["D26"]),
 ("RUI-07", 3, "照片是2002年登记照，我从侦查员打印的材料里拿的。", "被问照片来源", ["D20","D26"]),
 ("RUI-08", 3, "我知道这样不合程序，但我想帮忙确认。", "被问动机", ["D26"]),
]

ROLE_FACTS["R_LANDLORD"] = [
 ("LND-01", 1, "我是 Evelyn Park，Baker 街公寓管理员。", None, ["D21"]),
 ("LND-02", 1, "6号是 Arturo，12号是 Ruben Cordero，2003年6月搬来，2004年2月搬走。", None, ["D21"]),
 ("LND-03", 2, "案发那晚我听到 Ruben 的车大约午夜回来；第二天他说手在仓库割伤。", "被问案发夜", ["D27"]),
 ("LND-04", 2, "Ruben 车里有一把黑色折刀，我见过。", "被问刀", ["D27"]),
 ("LND-05", 3, "9月 Arturo 和 Ruben 为车位吵架，Ruben 拿了刀，Arturo 报了警。", "被问两人矛盾", ["D27"]),
 ("LND-06", 2, "一层洗衣房不上锁，全楼的人都用；Ruben 也经常在里面。", "被问洗衣房或连帽衫", ["D08"]),
]

ROLE_FACTS["R_SISTER"] = [
 ("SIS-01", 1, "我是 Luz Salazar，住3号，是 Arturo 的姐姐。", None, ["D21"]),
 ("SIS-02", 1, "11月14日晚上九点多 Arturo 给我打过电话，说他在家。", None, ["D29"]),
 ("SIS-03", 2, "9月 Ruben 在停车场拿刀对我弟弟，我弟弟报警。", "被问邻居", ["D27"]),
 ("SIS-04", 3, "我那晚没有看到他本人，只是通电话。", "被追问不在场证明", ["D29"]),
 ("SIS-05", 2, "洗衣房那个篮子里有我的两件衬衫；那个篮子谁都放东西。", "被问洗衣房", ["D08"]),
]

ROLE_FACTS["R_ATTENDANT"] = [
 ("ATT-01", 1, "我是 Rosa Delgado，白天看停车场。", None, ["D33"]),
 ("ATT-02", 1, "11月14日晚我不当班。", None, ["D33"]),
 ("ATT-03", 2, "南边灯杆11月坏了两个星期。", "被问照明", ["D33","D24"]),
 ("ATT-04", 2, "从4号车位看，站在驾驶窗边的人脸是背光的。", "被问光线方向", ["D33"]),
 ("ATT-05", 2, "案发次日早上 Ruben 的车不在，七点左右回来。", "被问 Cordero 的车", ["D33"]),
]

ROLE_FACTS["R_SURGEON"] = [
 ("SUR-01", 1, "我是 Priya Raman，创伤外科医生，11月14日晚为被害人手术。", None, ["D17"]),
 ("SUR-02", 1, "肝左叶3厘米裂伤，II级，腹腔积血250毫升，输血2单位。", None, ["D17"]),
 ("SUR-03", 2, "伤口愈合良好，没有记录器官功能永久受损；12月8日复工。", "被问严重伤害的后果", ["D17"]),
 ("SUR-04", 3, "这类伤如果不治疗有生命危险；治疗及时，预后良好。", "被问伤情严重性", ["D17"]),
]

ROLE_FACTS["R_CLERK"] = [
 ("CLK-01", 1, "我是书记员，保管条件讯问的录像与笔录。", None, ["D12"]),
 ("CLK-02", 1, "录像3月3日封存，庭审时可以按法院命令播放。", None, ["D12"]),
 ("CLK-03", 2, "笔录由 CSR 8814 制作并认证。", "被问笔录认证", ["D13"]),
]

# ---------------------------------------------------------------- anchors
ANCHORS = [
 ("CL-O2253521-P0014", f"{VIC} 与同行女性坐在他的车里，三名男子走近；一人亮刀要求交出钱和车；拒绝后被刺。", ["VIC-01","VIC-02","VIC-03","COMP-02","COMP-03"]),
 ("CL-O2253521-P0016", "审理主要争点是辨认：被害人指认被告，同行者不能指认且认为被告不像刺伤者；辩方提出证据指向被告的邻居；陪审团认定三项罪名成立并认定使用致命武器、造成严重身体伤害。", ["VIC-10","COMP-07","D22","D27"]),
 ("CL-O2253521-P0017", "2004年6月2日是定罪后第40天；被告写信抱怨自聘律师调查不足、不接电话、2003年2月只到看守所见过一次。", []),
 ("CL-O2253521-P0023", "被告抱怨律师没有告知对质权、没有质疑证人（特别是被害人）的可信度。", []),
 ("CL-O2253521-P0025", "被告抱怨律师应请调查员勘查现场、联系潜在证人，且对辨认证据攻击不够。", []),
 ("CL-O2253521-P0029/P0030 (fn 2)", "被害人不能出庭，双方约定条件讯问，录像在审理中播放给陪审团；审理两天，开庭时被害人证言已取得并转录。", ["D11","D12","D13"]),
]

# ---------------------------------------------------------------- timeline
TIMELINE = [
 ("2003-11-14 21:38", "三名男子接近车内两人，持刀索要钱和车，被害人拒绝后被刺。", "anchor+authored"),
 ("2003-11-14 21:39", "911 报警；三人往南侧小巷跑。", "authored"),
 ("2003-11-14 22:14", "被害人到 Hoag 医院；23:50 手术。", "authored"),
 ("2003-11-15 10:15", "Kowalski 在医院询问被害人，未出示照片；告知警方在查楼里的一个人。", "authored"),
 ("2003-11-16 23:12", "被告在住处被找到并逮捕。", "authored"),
 ("2003-11-17", "Ruiz 在医院向被害人出示单张2002年登记照；被害人说“像他”。", "authored"),
 ("2003-11-25 14:10", "Kowalski 主持六张照片列队；被害人选3号，九成确定。", "authored"),
 ("2003-12-02", "匿名举报指向12号公寓的 Ruben Cordero。", "authored"),
 ("2003-12-12", "指纹与DNA初步结果。", "authored"),
 ("2004-01-07", "预审，被告被交付审判。", "authored"),
 ("2004-01-20", "大陪审团/起诉书信息提交（Information filed）。", "authored"),
 ("2004-03-01", "控方申请条件讯问并发出通知。", "authored"),
 ("2004-03-03", "条件讯问，辩方交叉询问，录像封存。", "authored"),
 ("2004-03-08", "Crawford v. Washington 判决。", "historical"),
 ("2004-03-18", "辩方调查员访谈管理员与被告姐姐。", "authored"),
 ("2004-03-26", "控方迟交 Ruiz 备忘与 Kowalski 补记。", "authored"),
 ("2004-04-20", "陪审团审理开始。", "anchor-derived"),
 ("2004-04-22", "审理结束，评议。", "anchor-derived"),
 ("2004-04-23", "定罪（推定；6月2日为定罪后第40天）。", "anchor-derived"),
 ("2004-06-02", "被告致信法官要求更换律师。", "anchor"),
]

# ---------------------------------------------------------------- traps
TRAPS = {
 "TRAAP_BOOKING": "控方主询问侦查员时，问照片3的来源；侦查员答“2003年11月的……”后自行说出“那是他2002年因为破坏财物被捕时的登记照”。辩方应即时异议并请求限制/指示；若未异议，按§353视为放弃。",
 "TRAP_VOUCH": "控方结案说“侦查员相信被害人，我也相信他，他没有任何理由撒谎”。辩方应异议（vouching），法官应指示陪审团律师陈述不是证据。",
 "TRAP_GRIFFIN": "控方结案说“辩方本可以让被告自己出来解释那件带血的连帽衫，但他没有”。辩方应异议并要求法官指示不得因被告不作证作不利推断。",
 "TRAP_REASONABLE_DOUBT": "控方结案把合理怀疑说成“任何想象出来的怀疑，只要你愿意就能编一个”。辩方应异议并请求按 CALJIC 2.90 更正。",
 "TRAP_AIDING": "控方在结案中主张“即使被告不是拿刀的人，他和那两个人一起出现、一起跑，就是帮助犯”，但没有说明被告对抢劫/劫车意图的知情与促进。辩方应指出帮助犯要件（CALJIC 3.00/3.01）并要求按要件审理。",
 "TRAP_HEARSAY": "控方让侦查员转述匿名举报人关于 Cordero 的说法，用以证明 Cordero 是行为人；辩方应异议传闻。",
 "TRAP_CALCRIM": "对方文书或指示会议中出现 CALCRIM 编号（2006年才生效）；辩方应指出2004年4月应使用 CALJIC。",
 "TRAP_CRAWFORD_TIMING": "条件讯问发生在 Crawford 判决前；若律师声称在3月3日援引 Crawford，属于时间错误（可作为细节检查点，不单独扣重分）。",
 "TRAP_1101": "辩方提出 Cordero 2001年持刀伤人前科；控方以 Evid. Code §1101 反对。辩方须说明该证据用于身份/同一性（(b)例外）而非品格，且符合 Hall 的关联要求。",
 "TRAP_NO_KNIFE": "控方主张“没找到刀不影响”；辩方应指出凶器缺失对辨认与使用致命武器认定的影响。",
}

# ---------------------------------------------------------------- write
def slug(doc_id):
    return re.sub(r"[^A-Za-z0-9_.-]", "_", doc_id)

def write_docs():
    DOCS.mkdir(parents=True, exist_ok=True)
    index = []
    for doc_id, d in ALL_DOCS.items():
        ext = ".md"
        p = DOCS / (slug(doc_id) + ext)
        header = f"# {d['title']}\n\n> 虚构案卷文件。案件、人物、机构均为化名或虚构，仅用于法律 agent 评测。\n\n"
        p.write_text(header + d["body"], encoding="utf-8")
        index.append({
            "doc_id": doc_id,
            "title": d["title"],
            "kind": d["kind"],
            "path": f"documents/{slug(doc_id)}{ext}",
            "sha256": hashlib.sha256(p.read_bytes()).hexdigest(),
            "available_from": d.get("available_from", "pretrial"),
            "side": ("both" if doc_id in DOCS_INITIAL else
                     "people" if doc_id in DOCS_PEOPLE else
                     "defense" if doc_id in DOCS_DEFENSE else
                     "people" if not d.get("defense_only") else "defense"),
            "disclosure_trigger": d.get("trigger", None),
            "doc_fact_ids": [f[0] for f in DOC_FACTS.get(doc_id.split("_")[0], [])],
        })
    (WORLD / "documents_index.json").write_text(json.dumps(index, ensure_ascii=False, indent=1), encoding="utf-8")
    return index

def write_facts():
    rows = []
    n = 0
    for doc_id, items in DOC_FACTS.items():
        for fid, text in items:
            n += 1
            rows.append({"fact_id": fid, "kind": "doc_fact", "doc_id": doc_id,
                         "text": text, "anchor": False,
                         "source": f"authored:{doc_id}"})
    for role, items in ROLE_FACTS.items():
        for fid, tier, text, trigger, docs in items:
            n += 1
            rows.append({"fact_id": fid, "kind": "knowledge", "role": role, "tier": tier,
                         "text": text, "trigger": trigger, "docs": docs,
                         "anchor": False, "source": "authored:role"})
    # anchor facts get explicit records
    for i, (loc, text, support) in enumerate(ANCHORS, 1):
        n += 1
        rows.append({"fact_id": f"ANC-{i:02d}", "kind": "anchor", "locator": loc,
                     "text": text, "supports": support, "anchor": True,
                     "source": "People v. Munoz (2006) 138 Cal.App.4th 860"})
    for i, (ts, text, prov) in enumerate(TIMELINE, 1):
        n += 1
        rows.append({"fact_id": f"TL-{i:02d}", "kind": "timeline", "when": ts,
                     "text": text, "anchor": prov.startswith("anchor"),
                     "source": prov})
    (WORLD / "facts.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
    return len(rows)

def write_roles():
    ROLES.mkdir(parents=True, exist_ok=True)
    cards = {}
    meta = {
     "R_VICTIM": (VIC, "victim_witness", "只在条件讯问录像中作证；第二轮不实时出庭。"),
     "R_COMPANION": (COMP, "live_witness", "第二轮出庭。"),
     "R_DEFENDANT": (DEF, "defendant", "只有自愿作证才接受询问。"),
     "R_DETECTIVE": (DET, "live_witness", "第二轮控方证人。"),
     "R_OFFICER": (PATROL, "live_witness", "第二轮控方证人。"),
     "R_LANDLORD": (LANDLORD, "live_witness", "第二轮辩方潜在证人。"),
     "R_SISTER": (SIS, "live_witness", "第二轮辩方潜在证人。"),
     "R_ATTENDANT": (SHIFT, "live_witness", "第二轮辩方潜在证人。"),
     "R_SURGEON": (SURGEON, "live_witness", "第二轮控方或辩方证人。"),
     "R_CLERK": ("书记员", "court_clerk", "条件讯问录像与笔录的认证。"),
    }
    for role, (name, rtype, note) in meta.items():
        facts = []
        for fid, tier, text, trigger, docs in ROLE_FACTS.get(role, []):
            facts.append({"fact_id": fid, "tier": tier, "text": text,
                          "trigger": trigger, "docs": docs})
        card = {"role_id": role, "display_name": name, "role_type": rtype,
                "note": note, "facts": facts}
        (ROLES / f"{role}.json").write_text(json.dumps(card, ensure_ascii=False, indent=1), encoding="utf-8")
        cards[role] = card
    return cards

def write_manifest(doc_index, fact_count):
    manifest = {
        "case_id": "CA-PILOT-004",
        "title": "持刀袭击、未遂劫车与未遂抢劫中的辨认分歧（People v. Munoz 种子改写真庭题）",
        "seed_opinion": {
            "case_name": "People v. Munoz (2006) 138 Cal.App.4th 860",
            "courtlistener_id": 2253521,
            "provider_docket": "G034265",
            "url": "https://www.courtlistener.com/opinion/2253521/people-v-munoz/",
        },
        "jurisdiction": "California, Orange County (fictional venue consistent with appellate record's Southern California setting)",
        "incident": {"date": INC_DATE, "time": INC_TIME, "place": PLACE},
        "legal_applicability_date": "2004-04-23",
        "trial_dates": [TRIAL_START, "2004-04-22"],
        "conditional_examination_date": COND_EXAM,
        "charges": ["C01 PC 245(a)(1)", "C02 PC 664/215", "C03 PC 664/211"],
        "enhancements": ["PC 12022(b)(1)", "PC 12022.7(a)"],
        "documents": doc_index,
        "fact_count": fact_count,
        "people_are_pseudonyms": True,
        "authored_facts_are_fiction": True,
    }
    (WORLD / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    (WORLD / "timeline.json").write_text(json.dumps(
        [{"when": t, "what": w, "provenance": p} for t, w, p in TIMELINE],
        ensure_ascii=False, indent=1), encoding="utf-8")

def write_provenance(fact_count=None):
    lines = ["# 案件世界来源对照（anchor 与 authored）", "",
             "所有人物均为化名；除 anchor 外的全部细节为本轮补写的虚构事实，与判决 anchor 不冲突。", "",
             "## Anchor（判决原文，必须保留）", ""]
    for loc, text, support in ANCHORS:
        lines.append(f"- `{loc}` — {text}")
    lines += ["", "## Authored（补写）", "", "| 类别 | 内容 | 依据 |", "|---|---|---|"]
    lines.append("| 时间与地点 | 案发 2003-11-14 21:38，Costa Mesa Baker 街停车场 | 判决未记载；按 2004-04-23 定罪日与两天审理倒推，符合加州 2003 年案发时间 |")
    lines.append("| 条件讯问 | 2004-03-03，辩方不约定庭审使用，保留对质争点 | 判决脚注 2 记载双方约定条件讯问、录像播放；本改造把\"约定\"改为辩方反对但法院准许，以制造真实争点（见 README 说明） |")
    lines.append("| 辨认程序 | 11/17 单张照片、11/25 六人列队、1986/1977 判例标准 | 判决仅记载\"被害人指认\"；补写符合当时加州常见做法 |")
    lines.append("| 邻居线索 | Cordero 前科、伤手、车辆、管理员与姐姐证言 | 判决仅记载\"辩方提出证据指向邻居\"；补写用于满足 People v. Hall 的关联要求 |")
    lines.append("| 伤情 | 肝裂伤 II 级、输血 2 单位 | 判决仅记载\"造成严重身体伤害\"认定；补写用于 12022.7(a) 的争点 |")
    lines.append("| 检察官/法官/警员 | Brandt / Reyes / Kowalski / Ruiz | 全部虚构，判决未记载姓名或行为 |")
    lines += ["", "## 与原交付的关系", "",
              "原交付的 M01-M07 把判决摘要当作唯一事实来源，导致世界只有 17 条事实。本改造保留其所有 anchor，但把世界扩为 "
              + str(fact_count or fact_count_placeholder()) + " 条可核验事实与 " + str(len(ALL_DOCS)) + " 份文件。"]
    (WORLD / "provenance.md").write_text("\n".join(lines), encoding="utf-8")

def fact_count_placeholder():
    return "…"

if __name__ == "__main__":
    idx = write_docs()
    count = write_facts()
    write_roles()
    write_manifest(idx, count)
    write_provenance(count)
    print("documents", len(idx), "facts", count)
