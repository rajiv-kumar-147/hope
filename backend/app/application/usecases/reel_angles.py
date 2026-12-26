"""Curated reel-angle bank and no-repeat helpers.

Every reel starts from a *specific angle*, never from a broad word such as
"motivation".  The bank is local and free, so a fresh angle is available even
when every LLM key is exhausted.  When a topic is not in the bank we generate
custom angles from archetype templates, which gives effectively unlimited
variety for arbitrary subjects.
"""

from __future__ import annotations

import hashlib
import random
import re

# ---------------------------------------------------------------------------
# Pillars
# ---------------------------------------------------------------------------

PILLARS: dict[str, dict] = {
    "motivation": {
        "labels": {"en": "motivation", "hi": "मोटिवेशन", "hinglish": "motivation"},
        "aliases": ["motivation", "motivational", "inspiration", "inspire",
                    "प्रेरणा", "motiv", "motivating"],
    },
    "discipline": {
        "labels": {"en": "discipline", "hi": "अनुशासन", "hinglish": "discipline"},
        "aliases": ["discipline", "willpower", "will power", "consistency",
                    "self control", "self-control", "अनुशासन", "niyam"],
    },
    "finance": {
        "labels": {"en": "money", "hi": "पैसा", "hinglish": "paise"},
        "aliases": ["finance", "money", "wealth", "savings", "saving", "income",
                    "investment", "investing", "paisa", "paise", "पैसा", "धन",
                    "budget", "salary"],
    },
    "health": {
        "labels": {"en": "health", "hi": "सेहत", "hinglish": "sehat"},
        "aliases": ["health", "fitness", "workout", "weight", "sleep", "energy",
                    "सेहत", "स्वास्थ्य", "फिटनेस", "diet", "body"],
    },
    "relationships": {
        "labels": {"en": "relationships", "hi": "रिश्ते", "hinglish": "rishte"},
        "aliases": ["relationship", "relationships", "love", "marriage",
                    "friendship", "rishta", "रिश्ता", "प्यार", "couple",
                    "dating", "family"],
    },
    "career": {
        "labels": {"en": "career", "hi": "करियर", "hinglish": "career"},
        "aliases": ["career", "job", "work", "success", "business", "study",
                    "exam", "नौकरी", "करियर", "सफलता", "interview", "salary"],
    },
    "confidence": {
        "labels": {"en": "confidence", "hi": "आत्मविश्वास",
                   "hinglish": "confidence"},
        "aliases": ["confidence", "self worth", "self-worth", "self esteem",
                    "self-esteem", "overthinking", "people pleasing",
                    "आत्मविश्वास", "self respect", "boundaries"],
    },
    "habits": {
        "labels": {"en": "habits", "hi": "आदतें", "hinglish": "aadatein"},
        "aliases": ["habits", "habit", "productivity", "focus", "routine",
                    "procrastination", "आदत", "फोकस", "aadat", "discipline of"],
    },
    "facts": {
        "labels": {"en": "facts", "hi": "तथ्य", "hinglish": "facts"},
        "aliases": ["facts", "fact", "psychology", "didyouknow", "science",
                    "तथ्य", "brain", "mind", "human behavior"],
    },
}

_LANG_KEYS = ("en", "hi", "hinglish")


def language_key(language: str) -> str:
    """Map a display language ("Hindi", "English", ...) to a bank key."""
    low = (language or "").strip().lower()
    if low.startswith(("hi", "hind")):
        return "hi"
    if low.startswith("hing"):
        return "hinglish"
    return "en"


def resolve_pillar(topic: str, niche: str = "") -> str | None:
    """Return the best-matching pillar for a topic/niche, if any."""
    haystack = f" {topic or ''} {niche or ''} ".lower()
    best: tuple[int, str] | None = None
    for name, meta in PILLARS.items():
        for alias in meta["aliases"]:
            if alias and alias in haystack:
                score = len(alias)
                if best is None or score > best[0]:
                    best = (score, name)
    return best[1] if best else None


def pillar_label(pillar: str | None, language: str = "hi") -> str:
    key = language_key(language)
    if pillar and pillar in PILLARS:
        return PILLARS[pillar]["labels"].get(key) or PILLARS[pillar]["labels"]["en"]
    return {"hi": "मोटिवेशन", "hinglish": "motivation",
            "en": "motivation"}.get(key, "motivation")


# ---------------------------------------------------------------------------
# The bank: 8 specific angles per pillar, localised in three languages.
# ---------------------------------------------------------------------------

# (id, pillar, archetype, emotion, audience, en, hi, hinglish)
_ANGLE_ROWS: list[tuple[str, str, str, str, str, str, str, str]] = [
    # ---- motivation -----------------------------------------------------
    ("mot_5am_trap", "motivation", "mistake", "regret", "students",
     "The 5 AM trap: waking up early without a purpose is just tiredness in disguise.",
     "5 AM का जाल: बिना मकसद जल्दी उठना सिर्फ थकान है।",
     "5 AM ka jaal: bina maksad jaldi uthna sirf thakan hai."),
    ("mot_2min_rule", "motivation", "method", "hope", "everyone",
     "The 2-minute rule: motivation arrives after you start, not before.",
     "2 मिनट का नियम: मोटिवेशन शुरू करने के बाद आता है, पहले नहीं।",
     "2 minute ka rule: motivation shuru karne ke baad aata hai, pehle nahi."),
    ("mot_comparison_chapters", "motivation", "reframe", "relief",
     "young professionals",
     "You are not behind; you are comparing your chapter 1 with someone's chapter 20.",
     "आप पीछे नहीं हैं; आप अपने पहले अध्याय की तुलना किसी के बीसवें अध्याय से कर रहे हैं।",
     "Aap peeche nahi ho; aap apne chapter 1 ko kisi ke chapter 20 se compare kar rahe ho."),
    ("mot_one_reason", "motivation", "question", "curiosity", "everyone",
     "One reason stronger than 100 excuses: find your 'why' in the next 5 minutes.",
     "100 बहानों से मजबूत एक कारण: अगले 5 मिनट में अपना 'क्यों' ढूंढिए।",
     "100 bahaano se strong ek reason: agle 5 minute mein apna 'why' dhoondhiye."),
    ("mot_bad_day", "motivation", "contrarian", "curiosity", "students",
     "What successful people actually do on a bad day that nobody films.",
     "सफल लोग बुरे दिन में असल में क्या करते हैं, जो कोई नहीं दिखाता।",
     "Successful log bure din mein asal mein kya karte hain, jo koi nahi dikhata."),
    ("mot_routine_roommate", "motivation", "contrarian", "pride", "creators",
     "Motivation is a visitor; routine is the roommate that pays the rent.",
     "मोटिवेशन मेहमान है; दिनचर्या वह रूममेट है जो किराया देता है।",
     "Motivation mehmaan hai; routine woh roommate hai jo kiraya deta hai."),
    ("mot_25min_timer", "motivation", "method", "hope", "job seekers",
     "A 25-minute timer can beat a 5-hour plan you never start.",
     "25 मिनट का टाइमर उस 5 घंटे की योजना से बेहतर है जो शुरू ही नहीं होती।",
     "25 minute ka timer us 5 ghante ke plan se better hai jo shuru hi nahi hota."),
    ("mot_nobody_watching", "motivation", "transformation", "pride", "everyone",
     "The version of you that shows up when nobody is watching decides your future.",
     "जब कोई नहीं देख रहा हो तब आप जो बनते हैं, वही आपका भविष्य तय करता है।",
     "Jab koi nahi dekh raha ho tab aap jo bante ho, wahi aapka future decide karta hai."),

    # ---- discipline -----------------------------------------------------
    ("dis_remove_choice", "discipline", "contrarian", "relief", "everyone",
     "Discipline is not about motivation; it is about removing one choice.",
     "अनुशासन मोटिवेशन का नाम नहीं है; यह एक विकल्प हटा देने का नाम है।",
     "Discipline motivation ka naam nahi hai; yeh ek choice hata dene ka naam hai."),
    ("dis_never_miss_twice", "discipline", "method", "hope", "beginners",
     "The 2-day rule: never miss twice, because identity follows repetition.",
     "2 दिन का नियम: दो बार मत छोड़िए, क्योंकि पहचान दोहराव से बनती है।",
     "2 din ka rule: do baar mat chhodiye, kyunki identity repetition se banti hai."),
    ("dis_morning_phone", "discipline", "warning", "urgency", "students",
     "The first 30 minutes on your phone decide the next 12 hours.",
     "सुबह के पहले 30 मिनट फोन पर बिताना अगले 12 घंटे तय कर देता है।",
     "Subah ke pehle 30 minute phone par bitana agle 12 ghante decide kar deta hai."),
    ("dis_hard_easy_choice", "discipline", "contrarian", "curiosity",
     "young professionals",
     "The hard choice and the easy choice both hurt; only one pays you later.",
     "मुश्किल और आसान, दोनों विकल्प दर्द देते हैं; लेकिन बाद में एक ही फायदा देता है।",
     "Mushkil aur aasaan, dono choices dard deti hain; lekin baad mein sirf ek fayda deti hai."),
    ("dis_environment", "discipline", "method", "relief", "everyone",
     "Willpower is overrated: design the room so the right action is the lazy option.",
     "इच्छाशक्ति से ज्यादा मायने रखता है कमरा: सही काम को आसान बना दीजिए।",
     "Willpower se zyada matter karta hai room: sahi kaam ko easy bana dijiye."),
    ("dis_boring_25", "discipline", "challenge", "determination", "creators",
     "Do the boring thing for 25 minutes before you check if it is working.",
     "यह देखने से पहले कि काम हो रहा है या नहीं, 25 मिनट बोरिंग काम कीजिए।",
     "Yeh dekhne se pehle ki kaam ho raha hai ya nahi, 25 minute boring kaam kijiye."),
    ("dis_no_zero_day", "discipline", "method", "hope", "beginners",
     "A no-zero day: one page, one push-up, one line of code still counts.",
     "जीरो नहीं वाला दिन: एक पन्ना, एक पुश-अप, एक लाइन कोड भी मायने रखती है।",
     "No-zero day: ek page, ek push-up, ek line code bhi count karti hai."),
    ("dis_sleep_truth", "discipline", "warning", "surprise", "everyone",
     "You cannot out-discipline five hours of sleep.",
     "5 घंटे की नींद को अनुशासन से नहीं जीता जा सकता।",
     "5 ghante ki neend ko discipline se nahi jeeta ja sakta."),

    # ---- finance --------------------------------------------------------
    ("fin_first_10k", "finance", "curiosity", "hope", "beginners",
     "The first ₹10,000 is harder than the next ₹1,00,000; here is why.",
     "पहले ₹10,000 कमाना अगले ₹1,00,000 से मुश्किल है; वजह यह है।",
     "Pehle ₹10,000 kamana agle ₹1,00,000 se mushkil hai; wajah yeh hai."),
    ("fin_daily_100", "finance", "warning", "surprise", "students",
     "One daily ₹100 habit costs ₹36,500 a year; the small-expense trap.",
     "रोज का ₹100 खर्च साल में ₹36,500 बन जाता है; छोटे खर्चों का जाल।",
     "Roz ka ₹100 kharch saal mein ₹36,500 ban jata hai; chhote kharche ka jaal."),
    ("fin_emergency_math", "finance", "method", "security",
     "young professionals",
     "Before investing, build a 3-month emergency fund; here is the exact math.",
     "निवेश से पहले 3 महीने का इमरजेंसी फंड बनाइए; पूरा गणित यह है।",
     "Investment se pehle 3 mahine ka emergency fund banaiye; poora math yeh hai."),
    ("fin_salary_lifestyle", "finance", "contrarian", "regret",
     "young professionals",
     "A higher salary can make you poorer if your lifestyle grows faster.",
     "अगर खर्च आमदनी से तेज बढ़े, तो बड़ी सैलरी भी आपको गरीब बना सकती है।",
     "Agar kharch income se tez badhe, to badi salary bhi aapko gareeb bana sakti hai."),
    ("fin_50_30_20_india", "finance", "myth", "curiosity", "couples",
     "The 50/30/20 rule fails in India without this one change.",
     "भारत में 50/30/20 नियम इस एक बदलाव के बिना काम नहीं करता।",
     "India mein 50/30/20 rule is ek change ke bina kaam nahi karta."),
    ("fin_credit_45_days", "finance", "warning", "urgency", "everyone",
     "Credit cards are not free money; the 45-day game explained.",
     "क्रेडिट कार्ड मुफ्त पैसा नहीं है; 45 दिन का खेल समझिए।",
     "Credit card free paisa nahi hai; 45 din ka game samjhiye."),
    ("fin_skill_compounds", "finance", "reframe", "hope", "students",
     "The best investment in your 20s is not a stock; it is a skill that compounds.",
     "20 की उम्र में सबसे अच्छा निवेश शेयर नहीं, ऐसा हुनर है जो बढ़ता रहे।",
     "20 ki umar mein best investment stock nahi, aisa skill hai jo compound hota rahe."),
    ("fin_guaranteed_scam", "finance", "warning", "fear", "parents",
     "Three signs of a 'guaranteed return' scam that even smart people miss.",
     "'गारंटीड रिटर्न' के तीन संकेत जो स्मार्ट लोग भी नहीं पकड़ पाते।",
     "'Guaranteed return' ke 3 signs jo smart log bhi miss kar dete hain."),

    # ---- health ---------------------------------------------------------
    ("hea_sleep_debt", "health", "myth", "surprise", "students",
     "You cannot repay sleep debt on Sunday; try this 7-day experiment instead.",
     "रविवार को नींद का कर्ज नहीं चुकाया जा सकता; यह 7 दिन का प्रयोग कीजिए।",
     "Sunday ko neend ka karz nahi chukaya ja sakta; yeh 7 din ka experiment kijiye."),
    ("hea_10min_walk", "health", "method", "hope", "everyone",
     "A 10-minute walk after meals does more than you think.",
     "खाने के बाद 10 मिनट की सैर आपकी सोच से ज्यादा फायदा करती है।",
     "Khane ke baad 10 minute ki walk aapki soch se zyada fayda karti hai."),
    ("hea_veg_protein", "health", "mistake", "curiosity", "beginners",
     "The protein mistake in most Indian vegetarian meals.",
     "भारतीय शाकाहारी खाने की सबसे आम प्रोटीन गलती।",
     "Indian vegetarian khane ki sabse common protein galti."),
    ("hea_sitting_myth", "health", "myth", "relief", "young professionals",
     "Sitting is not the new smoking, but this 2-minute habit still helps.",
     "बैठना नया स्मोकिंग नहीं है, लेकिन यह 2 मिनट की आदत फायदा करती है।",
     "Baithna naya smoking nahi hai, lekin yeh 2 minute ki habit fayda karti hai."),
    ("hea_water_rule", "health", "myth", "curiosity", "everyone",
     "Eight glasses of water is not a rule; here is how to actually check.",
     "8 गिलास पानी कोई नियम नहीं है; असल जरूरत कैसे जांचें।",
     "8 glass paani koi rule nahi hai; asli zaroorat kaise check karein."),
    ("hea_46_breathing", "health", "method", "relief", "everyone",
     "The 4-6 breathing pattern that calms your body in 90 seconds.",
     "4-6 सांस का तरीका जो 90 सेकंड में शरीर को शांत कर देता है।",
     "4-6 breathing pattern jo 90 second mein body ko calm kar deta hai."),
    ("hea_no_gym", "health", "method", "hope", "beginners",
     "You do not need a gym to start; the 3-move beginner plan.",
     "शुरू करने के लिए जिम जरूरी नहीं; 3 कदमों की शुरुआती योजना।",
     "Shuru karne ke liye gym zaroori nahi; 3 moves ka beginner plan."),
    ("hea_hidden_sugar", "health", "warning", "urgency", "parents",
     "Hidden sugar in 'healthy' Indian snacks: three labels to check today.",
     "'हेल्दी' भारतीय स्नैक्स में छिपी चीनी: आज ये तीन लेबल देखिए।",
     "'Healthy' Indian snacks mein chhipi sugar: aaj yeh 3 labels dekhiye."),

    # ---- relationships --------------------------------------------------
    ("rel_if_they_wanted", "relationships", "contrarian", "curiosity", "women",
     "'If they wanted to, they would' is only half true; here is the missing half.",
     "'चाहते तो करते' आधा सच है; बाकी आधा सच यह है।",
     "'Chahte to karte' aadha sach hai; baaki aadha sach yeh hai."),
    ("rel_clear_no", "relationships", "reframe", "relief", "everyone",
     "The kindest thing you can say is a clear 'no'.",
     "सबसे दयालु बात जो आप कह सकते हैं, वह साफ 'ना' है।",
     "Sabse kind baat jo aap keh sakte ho, woh clear 'no' hai."),
    ("rel_6sec_repair", "relationships", "method", "hope", "couples",
     "The 6-second repair that saves an argument from becoming a fight.",
     "6 सेकंड की मरम्मत जो बहस को झगड़ा बनने से बचाती है।",
     "6 second ki repair jo behes ko jhagda banne se bachati hai."),
    ("rel_small_neglect", "relationships", "warning", "regret", "couples",
     "Relationships rarely fail from big fights; they fail from small neglect.",
     "रिश्ते बड़ी लड़ाइयों से कम, छोटी उपेक्षाओं से ज्यादा टूटते हैं।",
     "Rishte badi ladaiyon se kam, chhoti neglect se zyada tootte hain."),
    ("rel_three_friends", "relationships", "list", "clarity", "everyone",
     "Three friends everyone needs, and one type to avoid.",
     "हर किसी को तीन तरह के दोस्त चाहिए, और एक तरह से बचना चाहिए।",
     "Har kisi ko 3 tarah ke dost chahiye, aur ek type se bachna chahiye."),
    ("rel_money_before_marriage", "relationships", "method", "seriousness",
     "couples",
     "The money conversation every couple should have before marriage.",
     "शादी से पहले हर जोड़े को पैसों पर यह बात करनी चाहिए।",
     "Shaadi se pehle har couple ko paison par yeh baat karni chahiye."),
    ("rel_red_flag", "relationships", "contrarian", "empowerment", "women",
     "A red flag is not a project; it is information.",
     "रेड फ्लैग कोई प्रोजेक्ट नहीं, जानकारी है।",
     "Red flag koi project nahi, information hai."),
    ("rel_4part_apology", "relationships", "method", "hope", "everyone",
     "The apology that actually works has four parts.",
     "असली माफी के चार हिस्से होते हैं।",
     "Asli maafi ke 4 parts hote hain."),

    # ---- career ---------------------------------------------------------
    ("car_first_job_18m", "career", "reframe", "relief", "job seekers",
     "Your first job is not your final identity; the 18-month rule.",
     "पहली नौकरी आपकी आखिरी पहचान नहीं है; 18 महीने का नियम।",
     "Pehli naukri aapki last identity nahi hai; 18 month ka rule."),
    ("car_salary_3_sentences", "career", "method", "hope",
     "young professionals",
     "The three sentences that can raise your salary by 20%.",
     "तीन वाक्य जो आपकी सैलरी 20% बढ़ा सकते हैं।",
     "3 sentences jo aapki salary 20% badha sakte hain."),
    ("car_visibility", "career", "contrarian", "ambition", "creators",
     "Hard work is not enough; make your work visible in 5 minutes a week.",
     "सिर्फ मेहनत काफी नहीं; हफ्ते के 5 मिनट में अपना काम दिखाइए।",
     "Sirf mehnat kaafi nahi; hafte ke 5 minute mein apna kaam dikhaiye."),
    ("car_t_shape", "career", "method", "clarity", "students",
     "One skill is not a career; the T-shape explained in 30 seconds.",
     "एक हुनर करियर नहीं होता; 30 सेकंड में T-shape समझिए।",
     "Ek skill career nahi hota; 30 second mein T-shape samjhiye."),
    ("car_disagree_boss", "career", "method", "courage",
     "young professionals",
     "How to disagree with your boss without losing trust.",
     "भरोसा खोए बिना बॉस से असहमति कैसे जताएं।",
     "Trust khoye bina boss se disagreement kaise jatayein."),
    ("car_layoff_checklist", "career", "warning", "urgency", "everyone",
     "The layoff-proof checklist: four things to build before you need them.",
     "लेऑफ से बचाव की चेकलिस्ट: चार चीजें जरूरत से पहले बनाइए।",
     "Layoff-proof checklist: 4 cheezein zaroorat se pehle banaiye."),
    ("car_network_proof", "career", "reframe", "relief", "job seekers",
     "Networking is not asking for favors; it is collecting proof of your work.",
     "नेटवर्किंग एहसान मांगना नहीं, अपने काम का सबूत जमा करना है।",
     "Networking ehsaan maangna nahi, apne kaam ka proof collect karna hai."),
    ("car_exam_mistake", "career", "mistake", "regret", "students",
     "The exam mistake that wastes three months of preparation.",
     "वह परीक्षा गलती जो तीन महीने की तैयारी बर्बाद कर देती है।",
     "Woh exam galti jo 3 mahine ki taiyari barbaad kar deti hai."),

    # ---- confidence -----------------------------------------------------
    ("con_2sec_pause", "confidence", "method", "power", "everyone",
     "The two-second pause that makes people take you seriously.",
     "दो सेकंड का ठहराव जो लोगों को आपको गंभीरता से लेने पर मजबूर करता है।",
     "2 second ka pause jo logon ko aapko seriously lene par majboor karta hai."),
    ("con_people_pleasing_tax", "confidence", "reframe", "relief", "women",
     "People pleasing is a tax you pay for approval; here is the refund.",
     "लोगों को खुश करना स्वीकृति का टैक्स है; इसका रिफंड यह है।",
     "People pleasing approval ka tax hai; iska refund yeh hai."),
    ("con_worry_window", "confidence", "method", "relief", "overthinkers",
     "Overthinking is not thinking; try the 5-minute worry window.",
     "ज्यादा सोचना सोचना नहीं है; 5 मिनट की चिंता खिड़की आजमाइए।",
     "Overthinking thinking nahi hai; 5 minute ki worry window try kijiye."),
    ("con_posture", "confidence", "method", "hope", "students",
     "Your posture changes how you feel before it changes how you look.",
     "आपका शरीर आपकी भावना बदलता है, दिखने से पहले।",
     "Aapka posture aapki feeling badalta hai, dikhne se pehle."),
    ("con_say_no", "confidence", "method", "empowerment", "women",
     "How to say no without explaining yourself seven times.",
     "सात बार सफाई दिए बिना 'ना' कैसे कहें।",
     "7 baar explanation diye bina 'no' kaise kahein."),
    ("con_being_corrected", "confidence", "reframe", "relief",
     "young professionals",
     "Confidence is not never being wrong; it is being okay with being corrected.",
     "आत्मविश्वास कभी गलत न होने में नहीं, सुधार स्वीकार करने में है।",
     "Confidence kabhi galat na hone mein nahi, correction accept karne mein hai."),
    ("con_comparison_thief", "confidence", "myth", "relief", "students",
     "Comparison is a thief, but only if you leave the door open.",
     "तुलना चोर है, लेकिन सिर्फ तब जब आप दरवाजा खुला छोड़ दें।",
     "Comparison chor hai, lekin sirf tab jab aap darwaza khula chhod dein."),
    ("con_small_promises", "confidence", "method", "pride", "everyone",
     "Confidence is built by keeping small promises to yourself.",
     "आत्मविश्वास खुद से किए छोटे वादे निभाने से बनता है।",
     "Confidence khud se kiye chhote vaade nibhane se banta hai."),

    # ---- habits ---------------------------------------------------------
    ("hab_cue_runs_show", "habits", "reframe", "curiosity", "everyone",
     "Your habit is not the problem; the cue is running the show.",
     "आदत समस्या नहीं है; उसे चलाने वाला संकेत असली खिलाड़ी है।",
     "Habit problem nahi hai; use chalane wala cue asli player hai."),
    ("hab_20sec_phone", "habits", "method", "hope", "students",
     "The 20-second rule that makes you pick up your phone less.",
     "20 सेकंड का नियम जो फोन उठाना कम कर देता है।",
     "20 second ka rule jo phone uthana kam kar deta hai."),
    ("hab_1pct_tiny", "habits", "method", "hope", "beginners",
     "Make it so small you cannot say no: the 1% rule.",
     "आदत इतनी छोटी बनाइए कि 'ना' कह ही न सकें: 1% नियम।",
     "Habit itni chhoti banaiye ki 'no' keh hi na sakein: 1% rule."),
    ("hab_tracking", "habits", "reframe", "curiosity", "creators",
     "Tracking a habit changes it before you even try harder.",
     "आदत को ट्रैक करना, कोशिश से पहले ही उसे बदल देता है।",
     "Habit ko track karna, koshish se pehle hi use badal deta hai."),
    ("hab_morning_decision", "habits", "reframe", "clarity",
     "young professionals",
     "A morning routine is not a checklist; it is a decision you make once.",
     "सुबह की दिनचर्या चेकलिस्ट नहीं, एक बार लिया गया फैसला है।",
     "Morning routine checklist nahi, ek baar liya gaya decision hai."),
    ("hab_procrastination_emotion", "habits", "myth", "relief", "students",
     "Procrastination is not laziness; it is an emotion problem.",
     "टालना आलस नहीं, भावना की समस्या है।",
     "Procrastination aalas nahi, emotion ki problem hai."),
    ("hab_streak_myth", "habits", "myth", "curiosity", "everyone",
     "Streaks work until they don't; the smarter way to stay consistent.",
     "स्ट्रीक तब तक काम करती है जब तक टूटे नहीं; लगातार रहने का समझदार तरीका।",
     "Streak tab tak kaam karti hai jab tak toote nahi; consistent rehne ka smart tarika."),
    ("hab_evening_reset", "habits", "method", "calm", "parents",
     "The 10-minute evening reset that makes tomorrow easier.",
     "10 मिनट की शाम की सफाई जो कल को आसान बना देती है।",
     "10 minute ka evening reset jo kal ko aasaan bana deta hai."),

    # ---- facts ----------------------------------------------------------
    ("fac_brain_deletes", "facts", "curiosity", "surprise", "students",
     "Your brain deletes memories while you sleep; here is why that matters.",
     "नींद में दिमाग यादें मिटाता है; यह क्यों मायने रखता है।",
     "Neend mein dimaag memories delete karta hai; yeh kyun matter karta hai."),
    ("fac_salary_salt", "facts", "curiosity", "wonder", "everyone",
     "The word 'salary' comes from salt; the history in 30 seconds.",
     "'सैलरी' शब्द नमक से आया है; 30 सेकंड में इतिहास।",
     "'Salary' word namak se aaya hai; 30 second mein history."),
    ("fac_venus_day", "facts", "curiosity", "wonder", "students",
     "A day on Venus is longer than a year on Venus.",
     "शुक्र ग्रह पर एक दिन उसके एक साल से लंबा है।",
     "Venus par ek din uske ek saal se lamba hai."),
    ("fac_stomach_acid", "facts", "curiosity", "surprise", "everyone",
     "Your stomach acid can dissolve metal; your body rebuilds its lining every few days.",
     "पेट का एसिड धातु घोल सकता है; शरीर कुछ दिनों में अपनी परत बदल देता है।",
     "Pet ka acid metal dissolve kar sakta hai; body kuch dinon mein lining badal deti hai."),
    ("fac_66_days", "facts", "myth", "relief", "beginners",
     "It takes 66 days, not 21, to build an average habit.",
     "औसत आदत बनाने में 21 नहीं, 66 दिन लगते हैं।",
     "Average habit banane mein 21 nahi, 66 din lagte hain."),
    ("fac_bad_text_threat", "facts", "curiosity", "relief",
     "young professionals",
     "Your brain treats a bad text like a physical threat; the 90-second rule.",
     "दिमाग बुरे मैसेज को शारीरिक खतरे जैसा मानता है; 90 सेकंड का नियम।",
     "Dimaag bure message ko physical threat jaisa maanta hai; 90 second ka rule."),
    ("fac_memory_reconsolidation", "facts", "curiosity", "wonder", "everyone",
     "You do not remember events; you remember the last time you remembered them.",
     "आप घटनाएं याद नहीं रखते; आप उन्हें आखिरी बार याद करने की याद रखते हैं।",
     "Aap events yaad nahi rakhte; aap unhe last time yaad karne ki memory rakhte hain."),
    ("fac_attention_myth", "facts", "myth", "curiosity", "creators",
     "The average attention span is not eight seconds; here is what the data says.",
     "औसत ध्यान अवधि 8 सेकंड नहीं है; डेटा क्या कहता है।",
     "Average attention span 8 second nahi hai; data kya kehta hai."),
]

ANGLES: list[dict] = [
    {
        "id": row[0],
        "pillar": row[1],
        "archetype": row[2],
        "emotion": row[3],
        "audience": row[4],
        "text": {"en": row[5], "hi": row[6], "hinglish": row[7]},
        "source": "bank",
    }
    for row in _ANGLE_ROWS
]

_BY_PILLAR: dict[str, list[dict]] = {}
for _angle in ANGLES:
    _BY_PILLAR.setdefault(_angle["pillar"], []).append(_angle)

_ARCHETYPES = sorted({a["archetype"] for a in ANGLES})


# ---------------------------------------------------------------------------
# Custom angles for arbitrary topics
# ---------------------------------------------------------------------------

_CUSTOM_ROWS: list[tuple[str, str, str, str, str, str]] = [
    ("biggest_mistake", "mistake", "regret",
     "The biggest {topic} mistake that costs people years",
     "{topic} की सबसे बड़ी गलती जो सालों बर्बाद कर देती है",
     "{topic} ki sabse badi galti jo saalon barbaad kar deti hai"),
    ("nobody_tells", "contrarian", "curiosity",
     "What nobody tells you about {topic} until it is too late",
     "{topic} के बारे में वह सच जो देर होने तक कोई नहीं बताता",
     "{topic} ke baare mein woh sach jo der hone tak koi nahi batata"),
    ("7day_experiment", "challenge", "hope",
     "A 7-day {topic} experiment that changes the way you think",
     "{topic} का 7-दिन का प्रयोग जो सोच बदल देता है",
     "{topic} ka 7-din ka experiment jo soch badal deta hai"),
    ("2min_habit", "method", "hope",
     "The 2-minute {topic} habit that beats a 2-hour plan",
     "{topic} की 2 मिनट की आदत जो 2 घंटे की योजना से बेहतर है",
     "{topic} ki 2 minute ki habit jo 2 hour ke plan se better hai"),
    ("smart_people_wrong", "question", "curiosity",
     "Why smart people still get {topic} wrong",
     "स्मार्ट लोग भी {topic} में गलती क्यों करते हैं",
     "Smart log bhi {topic} mein galti kyun karte hain"),
    ("hidden_cost", "warning", "regret",
     "The hidden cost of ignoring {topic} for one more year",
     "{topic} को एक साल और नजरअंदाज करने की असली कीमत",
     "{topic} ko ek saal aur ignore karne ki asli keemat"),
    ("quiet_failure", "warning", "fear",
     "Three signs your {topic} strategy is quietly failing",
     "{topic} की रणनीति धीरे-धीरे फेल होने के 3 संकेत",
     "{topic} ki strategy dheere-dheere fail hone ke 3 signs"),
    ("one_question", "method", "clarity",
     "The one question that fixes bad {topic} decisions",
     "वह एक सवाल जो {topic} के गलत फैसले ठीक कर देता है",
     "Woh ek sawaal jo {topic} ke galat decisions theek kar deta hai"),
    ("30_days_later", "transformation", "hope",
     "What your {topic} routine looks like after 30 days",
     "30 दिन बाद आपकी {topic} की दिनचर्या कैसी दिखती है",
     "30 din baad aapki {topic} routine kaisi dikhti hai"),
    ("uncomfortable_truth", "contrarian", "curiosity",
     "The uncomfortable truth about {topic} nobody posts",
     "{topic} का वह कड़वा सच जो कोई पोस्ट नहीं करता",
     "{topic} ka woh kadwa sach jo koi post nahi karta"),
]

# Prefix variants multiply the custom rows (10) into 60 usable angles, so a
# topic stays fresh far longer than one week of daily reels.
_QUALIFIERS: list[tuple[str, str, str]] = [
    ("", "", ""),
    ("For students: ", "छात्रों के लिए: ", "Students ke liye: "),
    ("For first-jobbers: ", "पहली नौकरी वालों के लिए: ",
     "First jobbers ke liye: "),
    ("When you feel stuck: ", "जब मन अटका हो: ", "Jab mann atka ho: "),
    ("In your 20s: ", "20 की उम्र में: ", "20s mein: "),
    ("For late starters: ", "देर से शुरुआत करने वालों के लिए: ",
     "Late starters ke liye: "),
]


def _custom_angles(topic: str, pillar: str, language: str) -> list[dict]:
    subject = (topic or pillar_label(pillar, language) or "motivation").strip()
    key = language_key(language)
    out = []
    for slug, archetype, emotion, en, hi, hinglish in _CUSTOM_ROWS:
        for q_index, (q_en, q_hi, q_hing) in enumerate(_QUALIFIERS):
            texts = {"en": q_en + en, "hi": q_hi + hi,
                     "hinglish": q_hing + hinglish}
            raw = texts.get(key) or texts["en"]
            text = raw.format(topic=subject)
            variant = slug if q_index == 0 else f"{slug}_q{q_index}"
            digest = hashlib.sha1(
                f"{pillar}|{variant}|{subject.lower()}".encode("utf-8")
            ).hexdigest()[:10]
            out.append({
                "id": f"custom_{pillar}_{variant}_{digest}",
                "pillar": pillar,
                "archetype": archetype,
                "emotion": emotion,
                "audience": "everyone",
                "text": text,
                "source": "custom",
            })
    return out


# ---------------------------------------------------------------------------
# Choosing an angle
# ---------------------------------------------------------------------------

def pick_angle(topic: str = "", language: str = "hi", *,
               used_ids: set[str] | None = None,
               exclude_ids: set[str] | None = None,
               niche: str = "",
               trending: bool = False,
               rng: random.Random | None = None) -> dict:
    """Pick a fresh angle, never a fixed default sentence.

    ``used_ids`` is the recent cooldown set.  ``exclude_ids`` is for a manual
    reroll: the current card's angle is excluded even if it was never used.
    ``trending`` ignores the topic and samples across every pillar.
    """
    rng = rng or random.SystemRandom()
    key = language_key(language)
    used = {str(x) for x in (used_ids or set())}
    exclude = {str(x) for x in (exclude_ids or set())}
    pillar = None if trending else resolve_pillar(topic, niche)
    display_topic = (topic or "").strip()

    if trending:
        available = [a for a in ANGLES
                     if a["id"] not in used and a["id"] not in exclude]
        if not available:
            available = list(ANGLES)
        angle = dict(rng.choice(available))
    elif pillar:
        pool = list(_BY_PILLAR.get(pillar, []))
        available = [a for a in pool
                     if a["id"] not in used and a["id"] not in exclude]
        if not available:
            # The curated bank for this pillar is on cooldown. Custom angles
            # keep the reel fresh instead of repeating an old one.
            available = [a for a in _custom_angles(
                display_topic or pillar_label(pillar, key), pillar, key)
                if a["id"] not in used and a["id"] not in exclude]
        if not available:
            available = pool or _custom_angles(
                display_topic or pillar_label(pillar, key), pillar, key)
        angle = dict(rng.choice(available))
    else:
        subject = display_topic or pillar_label("motivation", key)
        available = [a for a in _custom_angles(subject, "custom", key)
                     if a["id"] not in used and a["id"] not in exclude]
        if not available:
            available = _custom_angles(subject, "custom", key)
        angle = dict(rng.choice(available))

    angle["language"] = key
    texts = angle.get("text")
    if isinstance(texts, dict):
        angle["variants"] = dict(texts)
        angle["text"] = texts.get(key) or texts.get("en") or ""
    angle["text"] = str(angle.get("text") or "")
    return angle


# ---------------------------------------------------------------------------
# Similarity gate
# ---------------------------------------------------------------------------

_WORD_RE = re.compile(r"[\w\u0900-\u097f]+", re.UNICODE)


def _words(text: str) -> set[str]:
    return {w.lower() for w in _WORD_RE.findall(str(text or ""))
            if len(w) > 1}


def _char_ngrams(text: str, n: int = 3) -> set[str]:
    flat = re.sub(r"[^\w\u0900-\u097f]+", "", str(text or "").lower())
    if len(flat) < n:
        return {flat} if flat else set()
    return {flat[i:i + n] for i in range(len(flat) - n + 1)}


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def similarity(a: str, b: str) -> float:
    """Rough paraphrase detector, language-agnostic.

    Uses token overlap plus character trigrams so small Hindi suffixes and
    English synonyms do not hide a repeated hook.
    """
    left, right = str(a or "").strip(), str(b or "").strip()
    if not left or not right:
        return 0.0
    if left.lower() == right.lower():
        return 1.0
    return max(_jaccard(_words(left), _words(right)),
               _jaccard(_char_ngrams(left), _char_ngrams(right)))


def max_similarity(text: str, others: list[str] | tuple[str, ...] | set[str]) -> float:
    best = 0.0
    for other in others or []:
        score = similarity(text, str(other or ""))
        if score > best:
            best = score
    return best


def is_too_similar(text: str, others: list[str] | tuple[str, ...] | set[str],
                   threshold: float = 0.55) -> bool:
    return max_similarity(text, others) > float(threshold)
