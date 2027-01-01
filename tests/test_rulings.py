"""Code extraction tests on real CROSS letters (excerpts quoted verbatim)."""

from dutycheck.rulings import extract_codes

# NY H83502: one product, one code.
SINGLE = (
    "RE: The tariff classification of Zinc Oxide from Japan Dear Mr. Watts: In your "
    "letter dated July 12, 2001, you requested a tariff classification ruling. The "
    "applicable subheading for Zinc Oxide will be 2817.00.0000, Harmonized Tariff "
    "Schedule of the United States, which provides for Zinc Oxide. The rate of duty "
    "will be Free."
)

# F82541: two products, two final codes.
SEVERAL = (
    "The applicable subheading for diamonds weighing not over 0.5 carat each will be "
    "7102.39.0010, Harmonized Tariff Schedule of the United States (HTS), which "
    "provides for diamonds, whether or not worked, but not mounted or set: "
    "nonindustrial: other, weighing not over 0.5 carat each. The rate of duty will be "
    "free. The applicable subheading for diamonds weighing over 0.5 carat each will be "
    "7102.39.0050, HTS, which provides for diamonds, whether or not worked, but not "
    "mounted or set: nonindustrial: other, weighing over 0.5 carat each."
)

# NY N318904: importer's proposal rejected, plus a chapter 99 code.
REJECTED = (
    "In your letter, you suggest classification of the product under subheading "
    "9817.00.5000 which is a special classification provision under which machinery, "
    "equipment and implements to be used for agricultural or horticultural purpose may "
    "be assessed. The product at issue is not a machinery classified in Chapter 84, nor "
    "a hand tool classified in Chapter 82. The bamboo stakes will be classified "
    "elsewhere. The applicable subheading for the Bamboo Stakes will be 1401.10.0000, "
    "Harmonized Tariff Schedule of the United States (HTSUS), which provides for "
    "“Vegetable materials of a kind used primarily for plaiting (for example, bamboos, "
    "rattans, reeds, rushes, osier, raffia, cleaned, bleached, or dyed cereal straw and "
    "lime bark): Bamboos.” The rate of duty will be Free. Pursuant to U.S. Note 20 to "
    "Subchapter III, Chapter 99, HTSUS, products of China classified under subheading "
    "1401.10.0000, HTSUS, unless specifically excluded, are subject to an additional 25 "
    "percent ad valorem rate of duty. At the time of importation, you must report the "
    "Chapter 99 subheading, i.e., 9903.88.03, in addition to subheading 1401.10.0000, "
    "HTSUS, listed above."
)

# I89446: chapter 99 codes alongside the final code.
CHAPTER_99 = (
    "The applicable subheading for the nonalloy steel clad plate will be 7210.90.1000, "
    "Harmonized Tariff Schedule of the United States (HTS), which provides for "
    "flat-rolled products of iron or nonalloy steel, of a width of 600 mm or more, "
    "clad, plated or coated, other, clad. The rate of duty will be 0.6 percent ad "
    "valorem. On March 5, 2002, President Bush proclaimed additional tariffs and quotas "
    "on a number of steel mill products for a period of three years. Products "
    "classified under HTS subheading 7210.90.1000, unless specifically excluded, are "
    "subject to additional duties. See subheadings 9903.72.50 through 9903.72.62, copy "
    "attached."
)

# H312773: a ship-passenger ruling with no tariff code.
NO_CODE = (
    "RE: Revocation of Ruling Letter HQ H309672 (July 15, 2020) Dear Mr. Giffin: This "
    "letter is to inform you that pursuant to 19 C.F.R. § 177.12(b) this office is "
    "revoking HQ H309672 (July 15, 2020) effective immediately. In H309672, this office "
    "determined that your proposal to use a non-coastwise-qualified vessel to install "
    "wind turbine generator (“WTG”) units would not violate the Jones Act, 46 U.S.C. § "
    "55102, and the Passenger Vessel Services Act (“PVSA”), 46 U.S.C. § 55103."
)


# HQ H249752: quotes the revoked NY ruling's code, then holds a different one.
REVOCATION = (
    "The applicable subheading for both style Hoooked Zpagetti cordage and Hoooked "
    "Zpagetti craft kit will be 5607.90.9000, HTSUS, which provides for “Twine, "
    "cordage, ropes and cables, whether or not plaited or braided and whether or not "
    "impregnated, coated, covered or sheathed with rubber or plastics: Other: Other.” "
    "HOLDING: By application of GRI 1, the subject Hoooked Zpagetti tubular knit yarn "
    "is classified in heading 5606, HTSUS. It is specifically provided for under "
    "subheading 5606.00.0010, HTSUSA (Annotated). EFFECT ON OTHER RULINGS: NY N200641, "
    "dated January 23, 2012, is hereby REVOKED."
)

# NY I84586: a country-of-origin HOLDING after the final code, no revocation.
ORIGIN_HOLDING = (
    "The applicable subheading for the door divider curtain will be 6303.12.0000, "
    "Harmonized Tariff Schedule of the United States Annotated (HTSUSA), which provides "
    "for curtains (including drapes) and interior blinds. HOLDING: The country of "
    "origin of the door divider is Korea."
)

# NY I89768: typo'd code with 9 digits.
MALFORMED = (
    "The applicable subheading for the product described will be 4820.50.000, "
    "Harmonized Tariff Schedule of the United States (HTS), which provides for: Albums "
    "(of paper or paperboard) for samples or for collections."
)

# NY N347170: "will be subheading <code>" wording.
WILL_BE_SUBHEADING = (
    "The applicable subheading for the reindeer plush toy will be subheading "
    "9503.00.0073, Harmonized Tariff Schedule of the United States (HTSUS)."
)


def test_single_code():
    assert extract_codes(SINGLE) == [("2817.00.0000", "final")]


def test_several_codes():
    assert extract_codes(SEVERAL) == [
        ("7102.39.0010", "final"),
        ("7102.39.0050", "final"),
    ]


def test_importer_proposal_rejected():
    assert extract_codes(REJECTED) == [
        ("1401.10.0000", "final"),
        ("1401.10.0000", "unknown"),
        ("9817.00.5000", "proposed"),
        ("9903.88.03", "other"),
    ]


def test_chapter_99_never_final():
    codes = extract_codes(CHAPTER_99)
    assert ("7210.90.1000", "final") in codes
    assert ("9903.72.50", "other") in codes
    assert ("9903.72.62", "other") in codes
    assert not [c for c, role in codes if c.startswith("99") and role == "final"]


def test_no_code_found():
    assert extract_codes(NO_CODE) == []


def test_revoked_code_is_not_final():
    # The holding uses "classified under", which we don't treat as final: unknown.
    assert extract_codes(REVOCATION) == [
        ("5606.00.0010", "unknown"),
        ("5607.90.9000", "unknown"),
    ]


def test_origin_holding_keeps_final():
    assert extract_codes(ORIGIN_HOLDING) == [("6303.12.0000", "final")]


def test_malformed_code_is_dropped():
    assert extract_codes(MALFORMED) == []


def test_will_be_subheading_wording():
    assert extract_codes(WILL_BE_SUBHEADING) == [("9503.00.0073", "final")]


# NY N333135: "You have suggested" wording.
HAVE_SUGGESTED = (
    "You have suggested that the yarn should be classified under subheading "
    "5206.11.0000, Harmonized Tariff Schedule of the United States, (HTSUS), which "
    "provides for “Cotton yarn (other than sewing thread), containing less than 85 "
    "percent by weight of cotton, not put up for retail sale: Single yarn, of uncombed "
    "fibers: Not exceeding"
)

# NY N343624: Customs agrees with the importer in the decision sentence itself.
CUSTOMS_AGREES = (
    "As you suggest in your letter, the applicable subheading for the 3-in-1 Ear, "
    "Forehead and Touchless Infrared Thermometer will be 9025.19.8010, HTSUS, which "
    "provides for “Hydrometers and similar floating instruments, thermometers, "
    "pyrometers, barometers, hygrometers and psychrometers, recording or no"
)

# NY N324344: the importer's claim uses Customs' own "applicable subheading" wording.
IMPORTER_USES_FINAL_WORDING = (
    "In your letter, you suggest the applicable subheading for the Star Shower motion "
    "image projector is 9008.50.4000, Harmonized Tariff Schedule of the United States "
    "(HTSUS)."
)

# NY N337193: a sentence ending in a closing quote, right before the decision.
QUOTE_BEFORE_DECISION = (
    "As the paper would not be considered made from man-made fibers, the proposed "
    "subheading would not be appropriate for this product and instead it would be "
    "classified as being made “of other materials.” The applicable subheading for this "
    "“Paper Pumpkin,” item number DV6-OXRFA503, will be 6702.90.6500, HTSUS."
)


def test_have_suggested_is_proposed():
    assert ("5206.11.0000", "proposed") in extract_codes(HAVE_SUGGESTED)


def test_customs_agreeing_gives_final_and_proposed():
    assert extract_codes(CUSTOMS_AGREES) == [
        ("9025.19.8010", "final"),
        ("9025.19.8010", "proposed"),
    ]


def test_importer_claim_is_not_final():
    assert extract_codes(IMPORTER_USES_FINAL_WORDING) == [("9008.50.4000", "proposed")]


def test_sentence_ending_in_quote_keeps_final():
    assert extract_codes(QUOTE_BEFORE_DECISION) == [("6702.90.6500", "final")]


# NY N339867: the importer argues AGAINST the code that Customs then chose.
NEGATED_PROPOSAL = (
    "In your request, you suggest that this would not be classified under subheading "
    "3926.90.2100, Harmonized Tariff Schedule of the United States (HTSUS), as it is "
    "unlike the other items listed in this subheading, which are generally used for "
    "personal health care. We disagree and note that the language of this subheading "
    "does not apply restrictions to use or environment of use."
)

# NY N349663: a real proposal, then a second sentence arguing against another code.
PROPOSAL_THEN_NEGATION = (
    "You proposed classifying the seal carriers in subheading 8708.99.8180, "
    "Harmonized Tariff Schedule of the United States (HTSUS), as other vehicle parts "
    "and accessories. You also state that the seal carriers cannot be considered for "
    "classification in subheading 8708.80, HTSUS, which provides for suspension "
    "systems and parts, because they are not principal components like 'suspension "
    "systems' or 'shock absorbers' as stipulated in 8708.80. We disagree."
)


def test_negated_proposal_is_not_proposed():
    codes = extract_codes(NEGATED_PROPOSAL)
    assert ("3926.90.2100", "proposed") not in codes
    assert codes == [("3926.90.2100", "unknown")]


def test_negation_only_affects_the_code_argued_against():
    codes = extract_codes(PROPOSAL_THEN_NEGATION)
    assert ("8708.99.8180", "proposed") in codes
    assert ("8708.80", "proposed") not in codes


def test_not_in_tariff_text_after_the_code_keeps_the_proposal():
    # "not put up for retail sale" comes after the code, in the quoted tariff text.
    assert ("5206.11.0000", "proposed") in extract_codes(HAVE_SUGGESTED)


# NY I82872: "should not be classified in X, but rather in Y" - Y is the proposal.
NEGATION_THEN_BUT_RATHER = (
    "Because of this, you state that the Puck Cream Pure and Natural should not be "
    "classified in subheading 0402.99.7000 or 0402.99.9000, HTSUS, but rather should "
    "be classified in subheading 0402.91.1000 or 0402.91.7000, HTSUS, depending on "
    "whether it is entered under quota or not."
)

# NY K87695: "did not apply" is not a negated classification.
ALTERNATIVE_PROPOSAL = (
    "In your letter you suggested that if subheading 6911.10.38 did not apply, the "
    "pepper shaker could be classified in subheading 6911.10.41, HTS, under the "
    "provision for tableware, kitchenware, other household articles."
)

# NY N248170: tariff wording "not elsewhere specified" before the proposed code.
TARIFF_WORDING_WITH_NOT = (
    "In your letter, you suggest the product be classified in the provision for food "
    "preparations not elsewhere specified or included…other, subheading 2106.90.9997, "
    "Harmonized Tariff Schedule of the United States."
)


def test_but_rather_ends_the_negation():
    codes = extract_codes(NEGATION_THEN_BUT_RATHER)
    assert ("0402.99.7000", "proposed") not in codes
    assert ("0402.99.9000", "proposed") not in codes
    assert ("0402.91.1000", "proposed") in codes


def test_not_apply_is_not_a_negated_classification():
    assert ("6911.10.41", "proposed") in extract_codes(ALTERNATIVE_PROPOSAL)


def test_tariff_wording_with_not_keeps_the_proposal():
    assert ("2106.90.9997", "proposed") in extract_codes(TARIFF_WORDING_WITH_NOT)


# NY L85149: Customs rejecting the importer's proposal. The code stays proposed.
CUSTOMS_REJECTS_PROPOSAL = (
    "Thus the bag is not classified under subheading 3923.21.0090, HTS, as you suggest."
)


def test_customs_negation_keeps_the_importer_proposal():
    assert ("3923.21.0090", "proposed") in extract_codes(CUSTOMS_REJECTS_PROPOSAL)
