import pandas as pd

# Sheet 1: Legal Q&A Knowledge Base
qa_data = {
    "Category": [
        "Criminal Law", "Criminal Law", "Criminal Law",
        "Family Law", "Family Law", "Family Law",
        "Property Law", "Property Law", "Property Law",
        "Contract Law", "Contract Law", "Contract Law",
        "Employment Law", "Employment Law", "Employment Law",
        "Civil Law", "Civil Law", "Civil Law",
        "Tax Law", "Tax Law"
    ],
    "Keywords": [
        "bail, arrest, custody, police, FIR",
        "murder, homicide, IPC 302, death penalty",
        "theft, robbery, IPC 379, stolen property",
        "divorce, separation, marriage dissolution",
        "child custody, guardianship, minor",
        "alimony, maintenance, spouse support",
        "property dispute, land, real estate",
        "rent, tenant, landlord, eviction",
        "will, inheritance, succession, estate",
        "contract breach, agreement violation",
        "contract valid, legally binding agreement",
        "contract termination, cancellation clause",
        "wrongful termination, fired, dismissed",
        "salary dispute, unpaid wages, overtime",
        "workplace harassment, discrimination",
        "defamation, slander, libel",
        "negligence, tort, personal injury",
        "injunction, restraining order, stay order",
        "income tax, IT return, tax evasion",
        "GST, goods services tax, tax notice"
    ],
    "Question": [
        "What should I do if I get arrested?",
        "What are the penalties for murder under Indian law?",
        "What are my rights if my property is stolen?",
        "What is the legal process for divorce in India?",
        "How is child custody decided in India?",
        "How is alimony calculated in India?",
        "How do I resolve a property dispute?",
        "What are tenant rights in India?",
        "How do I contest a will in India?",
        "What happens if someone breaches a contract?",
        "What makes a contract legally valid?",
        "Can I terminate a contract legally?",
        "What can I do if I am wrongfully terminated?",
        "How do I recover unpaid salary?",
        "What to do in case of workplace harassment?",
        "Can I sue someone for defamation?",
        "How do I file a negligence claim?",
        "How do I get a restraining order?",
        "What happens if I don't file income tax?",
        "How do I respond to a GST notice?"
    ],
    "Answer": [
        "If arrested, you have the right to remain silent and consult a lawyer immediately. The police must inform you of the reason for arrest. You can apply for bail. Under Section 41A CrPC, the police must give a notice before arrest in cognizable offenses. Contact a lawyer within 24 hours.",
        "Under IPC Section 302, murder is punishable by death or life imprisonment plus fine. The court considers aggravating and mitigating factors. Capital punishment is awarded only in 'rarest of rare' cases per the Supreme Court's guidelines.",
        "File an FIR immediately at the nearest police station. Provide all evidence like receipts, photos, or witnesses. Under IPC 379, theft is cognizable — police must investigate. You can also file a complaint before the Magistrate under CrPC Section 190.",
        "Divorce can be filed under Hindu Marriage Act (mutual consent u/s 13B or contested u/s 13), Special Marriage Act, or Muslim/Christian personal laws. Mutual consent divorce takes 6-18 months; contested can take years. A family court handles all proceedings.",
        "Courts decide child custody based on the 'best interest of the child' principle. Factors include the child's age, parent's financial stability, emotional bond, and preference (if child is old enough). Both parents retain visiting rights unless the court restricts them.",
        "Alimony is calculated based on spouse income, standard of living during marriage, duration of marriage, and spouse's needs. Under Section 125 CrPC, maintenance can be up to the spouse's income. Courts typically award 25-30% of the husband's net income as maintenance.",
        "Collect all ownership documents: sale deed, title deed, property tax receipts. File a civil suit in the District Court for declaration of title. You can also approach the revenue court for agricultural land disputes. Mediation is recommended before litigation.",
        "Tenants are protected under the Rent Control Acts of respective states. A landlord cannot evict a tenant without proper notice (usually 15-30 days) and a court order. Tenants have the right to receipt for rent paid, basic amenities, and protection from illegal eviction.",
        "A will can be contested within 12 years of probate. Grounds include: testator's mental incapacity, undue influence, fraud, or improper execution. File a caveat in Probate Court. Succession Certificate from the Civil Court is needed for movable assets.",
        "The non-breaching party can claim damages, specific performance, or contract rescission. File a civil suit under the Indian Contract Act 1872. You can claim actual losses plus consequential damages. Arbitration clause in contracts can fast-track resolution.",
        "A valid contract requires: offer and acceptance, consideration (payment/value), free consent (no coercion/fraud), legal purpose, and competent parties (18+, sound mind). Verbal contracts are valid but written contracts are easier to enforce in court.",
        "You can terminate a contract if: the other party breaches it, there's a valid termination clause, both parties mutually agree, or contract is impossible to perform (force majeure). Send a legal notice before termination to avoid liability.",
        "File a complaint with the Labour Commissioner within 3 years. Under Industrial Disputes Act, termination without valid reason or proper procedure is illegal. You can claim reinstatement or compensation. Also file before the Labour Court if unresolved.",
        "File a complaint with the Labour Court or Labour Commissioner. Under Payment of Wages Act, salary must be paid by 7th or 10th of next month. You can also send a legal notice to employer demanding dues within 30 days before filing a lawsuit.",
        "File an internal complaint with the ICC (Internal Complaints Committee) under POSH Act 2013. If no resolution, file a complaint with the Local Complaints Committee. You can also file a police complaint. The employer is legally liable to maintain a safe workplace.",
        "Yes, defamation is both a civil wrong (tort) and a criminal offense (IPC 499-500). Civil suit allows you to claim compensation for reputation damage. Criminal complaint can lead to 2 years imprisonment for the offender. Collect evidence: screenshots, witnesses, etc.",
        "File a civil suit for negligence under tort law in the District Court. Establish: duty of care, breach of duty, causation, and actual damage. In cases of medical negligence, file with Consumer Forum. Keep all medical records and evidence of loss.",
        "Apply for an injunction/restraining order in the Civil Court under Order 39 CPC. For domestic violence, apply under DV Act 2005 in the Magistrate Court within 24 hours. The court may grant an ex-parte temporary injunction for urgent protection.",
        "Non-filing of ITR attracts penalty up to ₹10,000 under Section 234F. Tax evasion can lead to prosecution under Section 276C with up to 7 years imprisonment. File belated returns immediately. A CA can help negotiate with tax authorities.",
        "Respond to GST notice within 7-30 days as specified. Consult a CA immediately. Provide all relevant documents: invoices, returns, books of accounts. You have the right to a hearing. If aggrieved, appeal to GST Appellate Authority within 3 months."
    ],
    "Reference_Section": [
        "CrPC Section 41, 50, 57; Article 22 Constitution",
        "IPC Section 302, 303; CrPC Section 235",
        "IPC Section 378-382; CrPC Section 154",
        "Hindu Marriage Act Section 13, 13B; Special Marriage Act Section 27",
        "Hindu Minority & Guardianship Act; Guardians & Wards Act",
        "CrPC Section 125; Hindu Adoption & Maintenance Act",
        "Transfer of Property Act; Registration Act 1908",
        "Rent Control Act (State-specific); Transfer of Property Act",
        "Indian Succession Act; Hindu Succession Act",
        "Indian Contract Act 1872, Section 73-75",
        "Indian Contract Act 1872, Section 10",
        "Indian Contract Act 1872, Section 56, 62",
        "Industrial Disputes Act 1947; Labour Laws",
        "Payment of Wages Act 1936; Minimum Wages Act",
        "POSH Act 2013; IPC Section 354A",
        "IPC Section 499-500; Law of Torts",
        "Law of Torts; Consumer Protection Act 2019",
        "CPC Order 39; Protection of Women from DV Act 2005",
        "Income Tax Act Section 139, 234F, 276C",
        "CGST Act Section 73-74; GST Appellate Authority"
    ],
    "Urgency_Level": [
        "High", "High", "High",
        "Medium", "High", "Medium",
        "Medium", "Medium", "Low",
        "Medium", "Low", "Low",
        "High", "High", "High",
        "Medium", "Medium", "High",
        "Medium", "Medium"
    ]
}

# Sheet 2: Case Types and Fees
fees_data = {
    "Case_Type": [
        "Criminal Defense", "Bail Application", "FIR Filing Assistance",
        "Divorce (Mutual)", "Divorce (Contested)", "Child Custody",
        "Property Dispute", "Will/Succession", "Rent Dispute",
        "Contract Dispute", "Labour/Employment", "Consumer Case",
        "Tax Matter", "Corporate Law", "RTI Filing"
    ],
    "Consultation_Fee": [
        2000, 1500, 1000,
        2000, 2500, 2000,
        2500, 1500, 1500,
        2000, 1500, 1000,
        2000, 3000, 500
    ],
    "Estimated_Court_Fee": [
        "500-5000", "200-2000", "50-200",
        "1000-3000", "2000-10000", "1000-5000",
        "Ad valorem", "500-2000", "500-1500",
        "Ad valorem", "200-500", "200-500",
        "500-2000", "1000-5000", "10"
    ],
    "Approximate_Duration": [
        "6 months - 5 years", "1-30 days", "Immediate",
        "6-18 months", "2-7 years", "6 months - 2 years",
        "1-10 years", "6 months - 3 years", "6 months - 2 years",
        "1-5 years", "6 months - 2 years", "3 months - 2 years",
        "1-3 years", "Variable", "30-90 days"
    ],
    "Court_Jurisdiction": [
        "Sessions/High Court", "Sessions Court", "Police Station/Magistrate",
        "Family Court", "Family Court", "Family Court",
        "Civil Court/Revenue", "Civil Court", "Rent Controller/Civil",
        "Civil Court/Arbitration", "Labour Court", "Consumer Forum",
        "Income Tax Appellate Tribunal", "NCLT/High Court", "Public Authority"
    ]
}

# Sheet 3: Lawyer Profile
profile_data = {
    "Field": [
        "Name", "Qualification", "Bar Council No.",
        "Experience", "Specialization", "Languages",
        "Office Address", "Contact", "Email",
        "Consultation Hours", "Emergency Contact", "Court"
    ],
    "Details": [
        "Adv. Rajesh Kumar Sharma", "LLB, LLM (Constitutional Law)", "BCI/DL/2005/12345",
        "18+ Years", "Criminal Law, Family Law, Property Law, Contract Law",
        "English, Hindi, Tamil",
        "Chamber No. 45, District Court Complex, New Delhi - 110001",
        "+91 98765 43210", "rajesh.sharma.advocate@legalmail.in",
        "Mon-Sat: 10 AM - 6 PM (By Appointment)", "+91 98765 43211", "Delhi High Court, District Courts Delhi"
    ]
}

# Write to Excel
with pd.ExcelWriter('/home/claude/lawyer_chatbot/data/lawyer_knowledge_base.xlsx', engine='openpyxl') as writer:
    pd.DataFrame(qa_data).to_excel(writer, sheet_name='QA_Knowledge_Base', index=False)
    pd.DataFrame(fees_data).to_excel(writer, sheet_name='Case_Fees', index=False)
    pd.DataFrame(profile_data).to_excel(writer, sheet_name='Lawyer_Profile', index=False)

print("✅ Sample Excel dataset created: lawyer_knowledge_base.xlsx")
print(f"  → QA_Knowledge_Base: {len(qa_data['Question'])} entries")
print(f"  → Case_Fees: {len(fees_data['Case_Type'])} entries")
print(f"  → Lawyer_Profile: {len(profile_data['Field'])} entries")
