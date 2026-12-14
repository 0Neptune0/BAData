"""Resolve option-independent stock unit meshes from exact visual prefab bindings."""
from collections import defaultdict
from contextlib import ExitStack
from struct import error as StructError

from badata.catalog.ba_icons import _addressables
from badata.replay.replay_prefab_rest import _bake_mesh, _component, _local, _lod0_renderer_refs, _trs, read_rest_meshes
from badata.replay.replay_unit_mesh import _BASE, _BODIES, _DLC, _convert, _rest_mesh_handler, merge_unit_meshes

_PREFIX = 'Assets/Resources_moved/ModelPrefabs/'
_BALTIC = 'dlc_2_baltic_assets_assets_all_c21b353bbd301006287a0d1b35d2829b.bundle'
_BALTIC_CAB = 'CAB-f398155a4cb6b98407c8b0deeb8582b0'
# The table includes the mount family directory in the carrier's identifier.
_CARRIER_PATHS = {'us_m1288/us_m1288_base': 'us/us_m1288_base'}
# Scoped to the exact stock ID and normalized catalog key; full asset path and GO pinned.
_PINNED_CARRIER_ALIASES = {
    (3, 'ru_bmp3'): ('RU/RU_BMP3_base', 6865337958803922597),
    (9, 'ru_t72b'): ('RU/RU_T72B_Base', -3612445505056865496),
    (44, 'ru_su-57'): ('Aircraft/RU_SU57', -1309734156090873102),
    (79, 'us_mh-6'): ('Helicopters/US_MH6', -6549116307551354760),
    (84, 'us_mtvr/us_mtvr'): ('US/US_MTVR', 6794962104899309849),
    (89, 'ru_bmd_4'): ('RU/RU_BMD4', 5257093830250277418),
    (90, 'ru_bmd-2/ru_bmd_2_base'): ('RU/RU_BMD2', -7272522461821368053),
    (106, 'us_ah-6'): ('Helicopters/US_AH6', -2997603849310499679),
    (151, 'ru_bmd_kornet'): ('RU/RU_BMD_KornetD', -2767926245158523246),
    (262, 'us_mh60_soar'): ('Helicopters/US_MH60M_SOAR', -782440386340488185),
    (302, 'us_c-130superhercules'): ('Aircraft/US_C130_SuperHercules', 385038999005901413),
    (303, 'us_c-130_harvest_hawk'): ('Aircraft/US_KC130_HarvestHawk', -4691749390729941505),
    (304, 'us_mc-130h'): ('Aircraft/US_MC130H', -2053036025318001255),
    (330, 'us_lha6'): ('Ships/US_LHA', -8087935917258055430),
    (477, 'ru_bmd_4'): ('RU/RU_BMD4', 5257093830250277418),
    (478, 'ru_bmd-2/ru_bmd_2_base'): ('RU/RU_BMD2', -7272522461821368053),
    (480, 'ru_bmp3'): ('RU/RU_BMP3_base', 6865337958803922597),
    (503, 'dlc2_leopard2a8_nomg'): ('DLC2/DLC2_Leopard2A8', -8347961275363784704),
}
_PINNED_CARRIER_BUNDLES = {'DLC2/DLC2_Leopard2A8': _BALTIC}
# UnitEcsBuilder.InitAnimation starts the game state, which hides Open.
_GAME_STATE_LOD0 = {
    301: (-4751946018608685989, -2521394709716706213,
          {(-6831290428424758181, -6193017678938114618),
           (758878365078412379, 5596021060601509318),
           (8147378194222177371, -7225472840948845114)}, 8147378194222177371),
}
# Standalone authored variants: never derive these IDs from an option.
_EXPLICIT_VARIANTS = {
    192: ('ru_bukm3', 'RU/RU_BUKM3', -6852422030635019964, _BASE),
    446: ('ru_2s5', 'RU/RU_2S5', 3360095102277615232, _BASE),
    611: ('dlc3_ka226t_cargo', 'DLC3/DLC3_KA226T_Cargo', -392441038839384131, _DLC),
    634: ('dlc3_kamaz_tor', 'DLC3/DLC3_KamAZ_Tor', 7398215436112202822, _DLC),
    637: ('dlc3_2s44_giatsintk', 'DLC3/DLC3_2S44_GiatsintK', 2021837868991051411, _DLC),
}
_VARIANT_CABS = {_BASE: 'CAB-1e53370fe5e57c593d6b445e251b8d1c',
                 _DLC: 'CAB-ea811bb1fa4654d105f0ec8194916c4d'}

# Exact same-prefab LOD1 carrier sets when the stock LOD0 has a weighted null bone.
# (bundle, full relative prefab stem, root GO, complete active LOD1 bindings)
_LOD1_CARRIERS = {
    198: (_BASE, 'RU/RU_TOS', -1319399838952051863, (
        (6452684715170212713, -6730411455471080599, 6128001900180208541),
        (6452684715170212713, -6542930958510249111, 7930980707024392418),
        (6452684715170212713, 8806888470093835113, 3235933541811994339),
        (6452684715170212713, -4999130642248488087, -5362835837660305759),
    )),
    501: (_BALTIC, 'DLC2/DLC2_XA180EST', -2347541315433897700, (
        (-9171106622007779044, -7664888566086082276, 8999579039220148116),
        (-9171106622007779044, 3800057937342456092, -8230501070299324198),
    )),
}

# Only separately mounted prefabs with verified carrier and mount body bindings.
# (carrier prefab, carrier body, mount prefab, mount body, extra nested LOD0 bindings)
# Native base integration instantiates static payload prefabs under the
# indexed carrier slot's first serialized WeaponTransform, retaining local TRS.
_NATIVE_SLOT_MOUNTS = {
    (102, 1): (155, 442767241041656498, -1108835746076902734, 6763976810618206898, 3515471519963921074, False),
    (102, 2): (725, 442767241041656498, -1108835746076902734, 5095155889100339890, -1974444131922167118, False),
    (263, 1): (155, 2653973098770274333, -3106900056810579939, -547105838945396707, 8307848677353068573, False),
    (263, 2): (725, 2653973098770274333, -3106900056810579939, -5327567354011052003, -4357051893162371043, False),
    (263, 3): (155, 2653973098770274333, -3106900056810579939, -8885430772201088995, 4873751953327527965, True),
    (263, 4): (185, 2653973098770274333, -3106900056810579939, -3241422347036518371, 6767275880048760861, False),
}
_NATIVE_SLOT_ASSETS = {
    155: ('Weapon/B8V20', -4802033829979105687, 0.041999999433755875,
          (-8435654306676025751, -2369310817537042839, 6086129428319791044)),
    725: ('Weapon/B8V20', -4802033829979105687, 0.041999999433755875,
          (-8435654306676025751, -2369310817537042839, 6086129428319791044)),
    185: ('Weapon/ATAKA_V_4', 9121288169444936844, 0.0,
          (-3430723483654681460, -6080885718281745268, 2667456089566041935)),
}

_MOUNTS = {
    (102, 154): (442767241041656498, -1108835746076902734, 2404597952313273197, 2592425642230590317, ()),
    # Stock full magazines; only the authored active ammo renderer per shell.
    (31, 40): (-8692153025512816424, -5456651065227820840, 3442425288132325505, -7953608037864509311,
               tuple((l, r, -70393481706715793) for l, r in (
                   (1720382116885164161, -8720593872304934783), (-1878413738439413631, 912718645355671681),
                   (-4097712455490801535, 9204229875413348481), (6713500581033734273, -8104124297919205247),
                   (-1347544401064890239, -1391083841010667391), (7048698893465546881, -1880409598966501247),
                   (6826783123068809345, 2507960084966535297), (-1777284721941876607, 9044956766312657025)))),
    (508, 1007): (6582566424031134841, -4604115202251881351, 9077889093351044371, 3354020555892978963,
                  tuple((l, r, 3305449814896741271) for l, r in (
                      (-5827864937253047021, -2993182966613019373), (3823870321112773907, -6252506867389172461),
                      (7889163903304332563, -3583605168392309485), (5930130582154573075, 2485307486085117203),
                      (2347347806632277267, -2511835370756639469), (-4946157837642631917, 7435043316090074387)))),
    (301, 597): (-4751946018608685989, 7422700582412639323, 4354089786362811489, -8786446721046358943, ()),
    (301, 970): (-4751946018608685989, 7422700582412639323, 218054541148636991, -5050245607936407745, ()),
    (172, 178): (1592126639654812390, -1942646935283123482, -7612259766521338816, 7265752633486763072, ()),
    (172, 249): (1592126639654812390, -1942646935283123482, 6435925268451585548, 2444807368820157964,
                 ((-7343624436879888884, 6186574051908480524, 3606773956856227485),
                  (4796402711308824076, -9085734756476424692, 706093268259132196))),
    (421, 871): (-2466205876931073599, 1548188363286702529, -7765033374986106817, 4978871740236793919,
                 ((-9032319125685761985, -6356344356043782081, -423492660454232964),
                  (5552549699541895231, -1296504586049320897, 97913308549354416),
                  (5552549699541895231, 8793304046130006079, -4229608506149039184))),
    (421, 875): (-2466205876931073599, 1548188363286702529, 5758109542153814424, -4581305193749511784,
                 ((4471682532403347864, 3894963769704612248, 771535955936839262),
                  (4471682532403347864, -1384023854482882152, 1575603393569850974),
                  (2541454385112252824, -7015245330870992488, -423492660454232964))),
    (421, 880): (-2466205876931073599, 1548188363286702529, 3342067667563913861, -4022494943225109883,
                 ((790930478409327237, 3099890619061445253, -8333376607610441367),
                  (-550180648070602107, 8344944377034252933, 6475928439957134706),
                  (-550180648070602107, 1495305113555968645, 4351338178093227378),
                  (-550180648070602107, 4607328023787676293, -203923459459867278),
                  (-550180648070602107, -2208677198191320443, -8966098604455191182),
                  (-550180648070602107, 4084142192911590021, -498873923157975694))),
    # The native no-existing-slot clone and unpack path preserves world pose.
    (90, 131): (-7272522461821368053, -379060186813527797,
                -3010219963393131123, 2024723559650934157,
                ((-1883389238978495091, -8084517487777170035, -6811163754963783079),)),
    # Exact stock 478 rows independently give [248, 135]; 248 differs
    # from 131 only in database ID/name and uses the same slot and key.
    (478, 248): (-7272522461821368053, -379060186813527797,
                 -3010219963393131123, 2024723559650934157,
                 ((-1883389238978495091, -8084517487777170035, -6811163754963783079),)),
    # Default option 501; the alternate Armored branch is inactive.
    (1, 2): (-7620532795500722823, -1686144601847626375,
             7153765615042507527, 8373503314559644423, ()),
    # Native default Msta M1, including the active nested Kord LOD0.
    (4, 3): (-8326781107875847592, 8726957072709345880,
             3227604959889355765, -1047382169274453003,
             ((671581079448155125, -8289647959561767947, -5689142291179205909),)),
    # TOW carrier includes the nested M240 model, not the crew figure.
    (6, 4): (3050767971483518375, -5445478408646425177,
             4052482766506462528, -4582152788375990976,
             ((251740493263441216, 8725930701045665088, -6539327715250003424),)),
    (10, 20): (2763656601359915776, 7917728873936820992,
               -2231172986052789803, -2546124543555323435, ()),
    # Default option 1904; cupola has no separate model prefab.
    (14, 12): (4719978310704474144, 4071069891145541664,
               4263855339134072863, -3297345637390993377, ()),
    (22, 19): (-395888551051722989, -4921921158789464301,
               -6420213316748305, -8432988662770467857,
               ((7452034665794993135, -5379104814619526161, 8712554151720833078),)),
    (24, 30): (-7829762336767603217, 765055744328928751,
               1165523649304045629, 2901093332910057533,
               ((-7882682098488399811, 2852738854685616189, 97913308549354416),
                (-7882682098488399811, -8944081512837306307, -4229608506149039184),
                (-3228600556472129475, 996832020996991037, 2655168683659476247))),
    (27, 33): (-7977761342104824087, 8932656615064770281,
               -7084245069713574050, 921159817735567198, ()),
    (28, 34): (5189568406764730071, 637418465735554775,
               6064753148719343581, 6442677127993829341, ()),
    (49, 71): (5501832888440866077, 7448846933208155421,
               2606003375680142654, -787773521447207618,
               ((5624083698830163262, -3248147443880673986, 8712554151720833078),)),
    (141, 178): (1592126639654812390, -1942646935283123482,
                 -7612259766521338816, 7265752633486763072, ()),
    (144, 187): (2026415753710845153, -9035484862630413087,
                 -7354722583952585670, 5726113866744695866, ()),
    (156, 203): (-1153218682914032246, 8072337749486843274,
                 8041690054894176224, -6963127767642060832, ()),
    # Exact rear art binding uses root/pritsep on both prefabs.
    (163, 237): (1706468702850791961, 8554777734026836505,
                 8167881096146118261, -6997459888580336011, ()),
    (173, 250): (-8598390784871827935, 1967086423568741921,
                 -5832250590343061423, 3621495721926467665, ()),
    (209, 346): (-1920985260320171908, 2300398394849089660,
                 -5959999385524818190, -6294923658191425806, ()),
    (214, 357): (-8071611499269336836, -3335753703448260356,
                 6911528497381897534, -9138698255059978946, ()),
    (215, 819): (4778037398917702358, -7527325770378353962,
                 41252131457392012, 4454169977674718604, ()),
    (220, 710): (-3686929956535251681, -3898185882329264865,
                 -8000065283673992057, -8752979629579021177, ()),
    (221, 374): (-2484851849818517945, 5188475393614958151,
                 -4443164954002789065, -3119304564465668809, ()),
    (223, 305): (7651659178829933499, 2970854298275670971,
                 558176858095813483, 5442791531611030379, ()),
    (227, 385): (635232135099953389, -10798867992629011,
                 89769736843816077, -6504634386020504435, ()),
    (228, 298): (8097789240410851529, -6388144573201233719,
                 7677572728715605409, 6190180378119435681, ()),
    (242, 938): (-2896572084477177957, 1443212784225537947,
                 4951656283250296824, -3631558262954653704, ()),
    (250, 459): (4491690175145501289, 1681456224609165929,
                 -2219372682506979584, 4178901846253188864, ()),
    (81, 218): (-7989906541902778097, -8894012839433162481, 1094647673452807412, -4373974589492116236,
                ((-8532010617769835276, 2007783616809977076, -6539327715250003424),
                 (-1761968994158394124, 5664058957789185268, -6539327715250003424))),
    (206, 335): (1592126639654812390, -1942646935283123482, 290410435045880919, -494283315665701801, ()),
    (391, 855): (4642599893767295566, 2394021642987442766, 2253483735433462110, -2401435518075813538, ()),
    (428, 982): (-7989906541902778097, -8894012839433162481, 1094647673452807412, -4373974589492116236,
                 ((-8532010617769835276, 2007783616809977076, -6539327715250003424),
                  (-1761968994158394124, 5664058957789185268, -6539327715250003424))),
    (365, 785): (3123226470738429049, -3975855892067908487,
                 -834333774891803014, 4796523751451762298, ()),
    (375, 799): (-4201021326662377663, -7874154049794154687,
                 957207772337295304, -4192594539539509304,
                 ((4745494577380216776, -4490519817635606584, -6539327715250003424),)),
    (383, 827): (256802327740707267, 9009139658825888195,
                 735468430456970944, -104989999176950080, ()),
    (498, 1040): (-8079391870350067865, 772174492209248103,
                  7454444801965270483, 4048232403590489555, ()),
    (543, 1012): (74434927748461632, 8627091346270598208,
                  -2823894030616440889, 7564790228441288647, ()),
    (545, 1062): (2170432544700932691, 4335196002587812435,
                  4133218418423830082, 7595297072701249090, ()),
    (389, 847): (40146064906529779, -2594599798378255373,
                 -7436102880128111718, -5907684943694435430,
                 ((1696680385356983194, -8100834408622232678, 4848481931146846464),
                  (1545871831280282522, 3984979964765629338, 4848481931146846464),
                  (9115559440484166554, 7280075514223815578, 4848481931146846464),
                  (4327436585109056410, -2373644420788425830, 4848481931146846464))),
    # Round 6: exact nested LOD0 bindings; separate crew/effects omitted.
    (16, 53): (-2579776552842324769, -1542514054609267489,
               -1303908270129249838, -4666321410268757550,
               ((-1778246915607854638, -2024282384145350190, -8966098604455191182),
                (-5629265962135617070, 8062365986005156306, -8966098604455191182),)),
    (20, 906): (-2984157028325322120, 7825476574355198584,
                -9078734045123111417, 4866611415360673287,
                ((5211399848941327879, 8081973697842124295, 2655168683659476247),)),
    (23, 190): (-1077511042104114011, 740645813756871845,
                6416668825663059280, -8152992767943756464, ()),
    (26, 32): (-5158255487474874758, -133992708285151622,
               5766802039214667969, 7522658511217260737,
               ((5944585928424847553, 1702333713603918017, -8966098604455191182),
                (-5823270672960685887, 8355922094419835073, -8966098604455191182),)),
    (30, 38): (8441566583578093110, -1438730312457066954,
               -5484746022409911875, -5233015786529472067,
               ((6838728856161632701, 1578311624198209981, -8966098604455191182),
                (176443951097856445, -3087130839019535939, -8966098604455191182),)),
    (33, 48): (4584955880657004793, -1727852003703707399,
               -8273184191840715707, 5844921791734152261,
               ((1122589164334349381, 1050419919680896069, 8712554151720833078),)),
    (34, 43): (-7578377765095165274, 4137521237389062822,
               -4392165311126568985, -32669490373394457, ()),
    (35, 44): (7332699175572286073, 8876214996095478393,
               3896372662378494602, 1572496216822184586,
               ((35041602056616586, 5628975808831486602, 97913308549354416),
                (35041602056616586, 6625811241755343498, -4229608506149039184),)),
    (37, 56): (363829736764993343, -2626565782588625089,
               869459656481946806, -5682426659910206282,
               ((-399093675648041802, -4786513557635613514, -8966098604455191182),
                (5403060990507465910, 2224679502184430774, -8966098604455191182),)),
    (41, 59): (2289571588406037541, -1546176463376626651,
               7524263116637900956, -4355207331893702500,
               ((-5610179235338350436, 696523839390781596, 97913308549354416),
                (-5610179235338350436, -2874691861319610212, -4229608506149039184),)),
    (47, 76): (-4334578409887341367, 3059389342657569993,
               -8885660445072953383, -3729194559418011687,
               ((5562653639307423705, -619740122249760807, -6539327715250003424),)),
    (52, 86): (-8730799648495132171, -9126309580230647307,
               3581422074007599901, 4197879557491407645,
               ((-1410636746915890403, -6314059399966737635, -6539327715250003424),)),
    (96, 144): (4764114715211598711, 5567316588339727223,
                6575910010807291341, -8970479656776069683,
                ((1697199569868066253, -2393646767209083443, -2931451959529865157),)),
    (99, 146): (3128483322686554082, 7570669438197448674,
                -897380552830585276, -7863726941113518524,
                ((-8397636175082260924, -5673069697132104124, 97913308549354416),
                 (-8397636175082260924, -4016190237905750460, -4229608506149039184),)),
    (152, 197): (-8340927036193341604, 2676723533606125404,
                 7099729899877909190, -1838600888716934458, ()),
    (153, 512): (3389022372595058438, 5552458003491669766,
                 -1296767754221256331, 1278157437560029557,
                 ((-8132302452934049419, 4250889890882191733, 9223178912698009843),
                  (-8132302452934049419, 3205199909498847605, 1982463024388966643),)),
    (154, 199): (6175497989670722209, -9048451064461829471,
                 -4553477037003597797, -4290365800999577573,
                 ((2711269796206450715, -5854854912815884261, -6539327715250003424),)),
    (159, 209): (32423061559068126, 467818871535912414,
                 -3624235248736406297, -6687077159502875417,
                 ((3379952967950791911, -2198924888602315545, 9223178912698009843),
                  (3379952967950791911, -4102260120811866905, 1982463024388966643),
                  (-5209389114108873497, 4715195937313912039, 9223178912698009843),
                  (-5209389114108873497, 2946348097754363111, 1982463024388966643),)),
    (162, 225): (2392601275507079482, 8057825218820766010,
                 3556057188881780741, 8710013848096788485,
                 ((8686030701988139013, -7174353181958746107, 8712554151720833078),)),
    (167, 238): (3706324913132403097, -2620979246118995559,
                 -8203897756042180615, -5578986699829196807, ()),
    (185, 279): (-53784767509494962, -3654820579686022322,
                 3391082484820550043, 8236772027804950939,
                 ((-7575599614661287525, 7485959439530926491, 97913308549354416),
                  (-7575599614661287525, 3381482074496967067, -4229608506149039184),)),
    (222, 376): (7675712042205245726, 9011353937693962526,
                 -3912547985988561529, -668344645949500025, ()),
    (249, 150): (-4334578409887341367, 3059389342657569993,
                 -1242404313808551718, 1974226162719539418,
                 ((4583529861030101210, 2639206727905001690, 8712554151720833078),)),
    (275, 746): (-9892011325956969, 6774025294449106071,
                 -2071614445668768293, 5066768818798880219,
                 ((-2703426805413091877, -5053271942394518053, 9223178912698009843),
                  (-2703426805413091877, 4235507211839497691, 1982463024388966643),
                  (770338059967358427, -35902102187907621, 9223178912698009843),
                  (770338059967358427, -7075485336454142501, 1982463024388966643),)),
    (430, 279): (-53784767509494962, -3654820579686022322,
                 3391082484820550043, 8236772027804950939,
                 ((-7575599614661287525, 7485959439530926491, 97913308549354416),
                  (-7575599614661287525, 3381482074496967067, -4229608506149039184),)),
    (453, 1): (-3432325269175561479, 6706259157277971193,
               -995400442156315404, -4604589125255525132,
               ((3685574198801304820, -584270111737803532, 97913308549354416),
                (3685574198801304820, -8344372491125027596, -4229608506149039184),)),
    (455, 917): (5892926494544914303, -7382077023603562625,
                 4410211196141004860, 6982348147102607420, ()),
    (457, 923): (1152790452328603199, 6259291099395792447,
                 -3204547167469635338, -876801707488446218,
                 ((-5075589279332566794, 9219909080083265782, 97913308549354416),
                  (-5075589279332566794, 2803087807567624438, -4229608506149039184),)),
    # The two root emission renderers instance one mesh at distinct authored transforms.
    (479, 971): (-7643181996159884441, -2367730688788815001,
                 -7714753344047933276, -8948781909384816476,
                 ((6952871568010582180, -3203713338540418908, -2931451959529865157),)),
    (480, 21): (6865337958803922597, 5512189620733697701,
                 -1619573331008611093, 8736640771586399467, ()),
    (499, 1013): (74434927748461632, 8627091346270598208,
                  -6292882961975589441, -8794240891410102849,
                  ((358588791105275327, -1433998294225107521, -5890156038363647015),)),
    (502, 1029): (-8756045635827155993, -2033932477123085337,
                  7835844123820611731, -8423941905483704173,
                  ((5461121894774855827, -2678385285553465197, 97913308549354416),
                   (5461121894774855827, 230957402124114067, -4229608506149039184),)),
    (503, 1003): (-8347961275363784704, 7398276019586762752,
                  8694254391957100759, 7209783765117147351, ()),
    (510, 1031): (-1475571139378584546, -7010533724453903330,
                  -6606184780291155881, -6770591765788731305, ()),
    (504, 1042): (-1421813380114315127, 6683063002981632137,
                  -3900852712965723134, 2985121109179902978,
                  ((-2511075693389272062, -4934479811471660030, -896680980846325031),)),
    (505, 1006): (4655220609133773431, 6499457498703397495,
                  -285757332239975407, 1859791248894491665,
                  ((6779669244378774545, -1160829491850740719, 97913308549354416),
                   (6779669244378774545, -8403210231664444399, -4229608506149039184),)),
    (509, 1008): (6145768646307219943, 3247787803951630823,
                  7105436133434633945, 7890352878312730329, ()),
    (531, 1043): (4076018637533070393, 8583951127041066041,
                  -5243731147801531126, 4659810009505426698,
                  ((-3334300441348903670, 4024378674774764810, -5890156038363647015),
                   (-3433928764174144246, -8942582139834503926, -5890156038363647015),)),
    (538, 1020): (349163758892047653, -3801628894990213851,
                  7236995509646519222, 344029280305998774, ()),
    (602, 1202): (4425084220484970316, 2832810746601826124,
                  -6613187668525487119, -4397013848945103887,
                  ((-5027189011023172623, 6732400740222790641, -2931451959529865157),)),
    (615, 1212): (-2155748878816060919, 6606819849996065289,
                  -8455589293823882822, 7346003700320700858,
                  ((-8563387753073931846, 5110288640271255994, -5689142291179205909),)),
}


# Tied native roots with exactly one independently pinned external visual.
_ORDER_INVARIANT_MOUNT = {81: 218, 206: 335, 391: 855, 428: 982}

# Exact root LOD0 only; the separate payload groups are deliberately not drawn.
_PINNED_AMMO_ROOTS = {
    (31, 40): (-1208737492996722559, 6356494398682165377, -3076841383533067888),
    (508, 1007): (-5346986484965772013, 4226513970504529171, 6615739859646096905),
}


def _placeholder_parts(prefab, assets, resource_path):
    """Resolve the exact stock placeholder's authored built-in mesh instances."""
    import numpy as np
    from UnityPy import Environment
    from UnityPy.helpers.MeshHelper import MeshHandler

    expected = (
        (1165089362015111438, -6033583820118734578, 10202),
        (6585549756734720270, 219434113158564110, 10208),
        (5254315662500972814, 8498325399002564878, 10206),
        (2273480904688617742, 1052995205213276430, 10202),
        (-2679643996051322610, 3181725588667451662, 10202),
        (-2144941279007717106, -1767081638409970, 10206),
        (4891488878338525454, -2337722949073352434, 10202),
        (-8519279842790061810, 7339543295522916622, 10206),
        (-4947038210237380338, 1679968430421002510, 10202),
        (2040596619076651278, 4221026120391411982, 10206),
        (7599571470906444046, -4546624701451450098, 10202),
        (-3901975224479758066, -2001122290334414578, 10206),
        (2068158053966301454, 8535789102529595662, 10202),
    )
    root = _local(prefab).parse_as_object()
    if (root.m_Name != 'PLACEHOLDER5' or len(assets.externals) < 3
            or assets.externals[2].path != 'Library/unity default resources'):
        raise ValueError('Unexpected stock placeholder dependency')
    rows = []
    seen = set()

    def visit(ref, parent, parent_id):
        if ref.path_id in seen:
            raise ValueError('Repeated stock placeholder transform')
        seen.add(ref.path_id)
        t = ref.parse_as_object()
        go = _local(t.m_GameObject).parse_as_object()
        if (t.m_Father.file_id, t.m_Father.path_id) != (0, parent_id):
            raise ValueError('Unexpected stock placeholder parent')
        if not go.m_IsActive:
            return
        matrix = parent @ _trs(t)
        if not parent_id and not np.allclose(matrix, np.eye(4)):
            raise ValueError('Unexpected stock placeholder root pose')
        for entry in go.m_Component:
            renderer = _local(entry.component)
            if renderer.type.name in ('LODGroup', 'SkinnedMeshRenderer'):
                raise ValueError('Unexpected stock placeholder renderer type')
            if renderer.type.name == 'MeshRenderer' and renderer.parse_as_object().m_Enabled:
                mesh_filter = _component(go, 'MeshFilter')
                mesh = mesh_filter.parse_as_object().m_Mesh
                if mesh.file_id != 3:
                    raise ValueError('Unexpected stock placeholder external slot')
                rows.append(((renderer.path_id, mesh_filter.path_id, mesh.path_id), matrix))
        for child in t.m_Children:
            visit(_local(child), matrix, ref.path_id)

    visit(_component(root, 'Transform'), np.eye(4), 0)
    if tuple(row for row, _ in rows) != expected:
        raise ValueError('Unexpected stock placeholder renderer bindings')
    names = {10202: 'Cube', 10206: 'Cylinder', 10208: 'Capsule'}
    handlers = {}
    with resource_path.open('rb') as stream:
        env = Environment(stream)
        for obj in env.objects:
            if obj.path_id not in names:
                continue
            if obj.type.name != 'Mesh' or obj.path_id in handlers:
                raise ValueError('Unexpected built-in placeholder mesh reference')
            mesh = obj.parse_as_object()
            if mesh.m_Name != names[obj.path_id]:
                raise ValueError('Unexpected built-in placeholder mesh name')
            handler = handlers[obj.path_id] = MeshHandler(mesh)
            handler.process()
        if handlers.keys() != names.keys():
            raise ValueError('Missing built-in placeholder mesh')
        return [_bake_mesh(handlers[row[2]], matrix) for row, matrix in rows]


def _static_bindings(prefab, *, lod_level=0):
    root = _local(prefab).parse_as_object()
    root_transform = _component(root, 'Transform')
    wrapper = (prefab.path_id == 3679795549125346936 and root.m_Name == 'NPC_F15EX'
               and root_transform.path_id == -1797525334943070600)
    if wrapper:
        child_ref, = (_local(ref) for ref in root_transform.parse_as_object().m_Children
                      if ref.file_id == 0 and ref.path_id == 1228421130952312440)
        child = child_ref.parse_as_object()
        owner_ref = _local(child.m_GameObject)
        owner = owner_ref.parse_as_object()
        if (owner_ref.path_id != -6379693850059143560 or owner.m_Name != 'US_F15EX'
                or not owner.m_IsActive or _local(child.m_Father).path_id != root_transform.path_id):
            raise ValueError('Unexpected stock aircraft wrapper child')
        lod_ref = _component(owner, 'LODGroup')
    else:
        lod_ref = _component(root, 'LODGroup')
    lod = lod_ref.parse_as_object()
    if not lod.m_Enabled or not lod.m_LODs or not lod.m_LODs[0].renderers:
        raise ValueError('Missing enabled prefab LOD0')
    if lod_level >= len(lod.m_LODs):
        raise ValueError('Missing pinned prefab LOD')
    refs = (_lod0_renderer_refs(prefab.path_id, lod_ref.path_id, lod) if lod_level == 0
            else [slot.renderer for slot in lod.m_LODs[lod_level].renderers])
    if wrapper and (lod_ref.path_id != 6628454081531086456
                    or _local(lod.m_GameObject).path_id != owner_ref.path_id
                    or tuple((ref.file_id, ref.path_id) for ref in refs) != (
                        (0, 6696259545639552632), (0, -798832105341188488), (0, 5148768820349568632))):
        raise ValueError('Unexpected stock aircraft wrapper LOD0')
    bindings = []
    for ref in refs:
        renderer_ref = _local(ref)
        if renderer_ref.type.name not in ('MeshRenderer', 'SkinnedMeshRenderer'):
            raise ValueError('Unsupported LOD0 renderer')
        renderer = renderer_ref.parse_as_object()
        if not renderer.m_Enabled:
            continue
        go = _local(renderer.m_GameObject).parse_as_object()
        transform = _component(go, 'Transform')
        seen = set()
        active = True
        while transform.path_id != root_transform.path_id:
            if transform.path_id in seen:
                raise ValueError('Cycle in prefab hierarchy')
            seen.add(transform.path_id)
            node = transform.parse_as_object()
            active &= bool(_local(node.m_GameObject).parse_as_object().m_IsActive)
            transform = _local(node.m_Father)
        if not active:
            continue
        mesh_ref = _local(renderer.m_Mesh if renderer_ref.type.name == 'SkinnedMeshRenderer'
                          else _component(go, 'MeshFilter').parse_as_object().m_Mesh)
        bindings.append((lod_ref.path_id, renderer_ref.path_id, mesh_ref.path_id))
    if not bindings or len({row[1] for row in bindings}) != len(bindings):
        raise ValueError('Missing or duplicate active LOD0 renderer')
    if wrapper and bindings != [(6628454081531086456, 6696259545639552632, -2126664805081397649),
                                (6628454081531086456, -798832105341188488, 3895486708240762479)]:
        raise ValueError('Unexpected stock aircraft wrapper active bindings')
    return root.m_Name, bindings


def _group(rows, column):
    groups = defaultdict(list)
    for row in rows:
        groups[row[column]].append(row)
    return groups


def _key(model):
    return model.replace('\\', '/').casefold()


def _default_mounts(unit_id, links, turrets, modifications, options):
    """Follow native original root order and explicit stock default overrides only."""
    selected = []
    mount_ids = set()
    sorted_links = sorted(links[unit_id], key=lambda row: row['Order'])
    for link in sorted_links:
        tid = link['TurretId']
        turret, = turrets[tid]
        mount_ids.add(tid)
        if turret['IsDefault']:
            if turret['ParentTurretId'] is not None or turret['IsDynamicTurret']:
                raise ValueError('Native default includes an unverified child or dynamic mount')
            selected.append((link['Order'], tid))
    # For these exact cases every original list index is overwritten by the
    # verified option slots, so the relative order of tied roots is immaterial.
    overwritten_tied_roots = {102: [(0, 153), (0, 154)],
                               172: [(0, 178), (0, 249), (1, 183)]}
    tied_override = overwritten_tied_roots.get(unit_id) == sorted(selected)
    # Installed OrderBy preserves source order for equal keys. Keep the
    # model-less slot: the original builder advances its index for that row.
    verified_bmd_tie = (unit_id == 478 and selected == [(0, 248), (0, 135)]
                        and not modifications[unit_id])
    if len({slot for slot, _ in selected}) != len(selected) and not (tied_override or verified_bmd_tie):
        # Without explicit overrides, zero external visuals or one independently pinned
        # mount do not require a tie-break between the native roots.
        if not any(row['IsDefault'] for mod in modifications[unit_id]
                   for row in options[mod['Id']]):
            external = [tid for _, tid in selected if turrets[tid][0].get('ModelFileName')]
            if not external:
                return ()
            if len(external) == 1 and _ORDER_INVARIANT_MOUNT.get(unit_id) == external[0]:
                return (turrets[external[0]][0],)
        raise ValueError('Ambiguous native default mount order')
    roots = [tid for _, tid in selected]
    overrides = {}
    for modification in modifications[unit_id]:
        defaults = [row for row in options[modification['Id']] if row['IsDefault']]
        if not defaults:
            expected_fallback = {
                102: {80: 223, 81: 226, 393: 1458, 802: 3307},
                172: {455: 1629},
                301: {426: 1534, 427: 1537, 428: 1540},
            }.get(unit_id, {}).get(modification['Id'])
            if expected_fallback is None:
                continue
            defaults = [row for row in options[modification['Id']] if row.get('Order') == 0]
            if len(defaults) != 1 or defaults[0]['Id'] != expected_fallback:
                raise ValueError('Unexpected stock Order-zero fallback')
        if len(defaults) > 1:
            # This installed build loads options in ascending Order and takes the
            # first IsDefault. Apply only to the audited, distinct-order conflicts.
            expected = {
                (171, 504): ((0, 1815, ()), (3, 1293, ((3, 615), (4, 615))),
                             (5, 1300, ((1, 615), (2, 615)))),
                (263, 255): ((2, 670, ((3, 155),)), (4, 674, ((3, 1414),))),
            }.get((unit_id, modification['Id']))
            signature = tuple(sorted(
                (row.get('Order'), row['Id'], tuple((slot, row[f'Turret{slot}Id'])
                 for slot in range(21) if row.get(f'Turret{slot}Id')))
                for row in defaults if type(row.get('Order')) is int
                and row.get('ReplaceUnitId') == 0 and row.get('IsDynamicTurretOption') is False
            ))
            if expected is not None and len(signature) == len(defaults) and signature == expected:
                defaults = [min(defaults, key=lambda row: row['Order'])]
        if len(defaults) > 1:
            candidates = []
            for row in sorted(defaults, key=lambda row: row['Id']):
                slots = ', '.join(f'{slot}={row[f"Turret{slot}Id"]}' for slot in range(21)
                                  if row.get(f'Turret{slot}Id'))
                candidates.append(f'{row["Id"]} [{slots or "no mount fields"}]')
            raise ValueError(f'Conflicting stock defaults for modification {modification["Id"]}: '
                             f'option IDs [slot=mount]: {"; ".join(candidates)}')
        option, = defaults
        if option['ReplaceUnitId'] or option['IsDynamicTurretOption']:
            # This exact stock self-reference neither changes the carrier ID nor selects a mount.
            if (unit_id == 12 and modification['Id'] == 735 and option['Id'] == 3111
                    and option['ReplaceUnitId'] == unit_id and not option['IsDynamicTurretOption']
                    and roots == [10] and not turrets[10][0].get('ModelFileName')
                    and all(option[f'Turret{slot}Id'] == 0 for slot in range(21))):
                continue
            raise ValueError('Default replacement or dynamic mount is unverified')
        for slot in range(21):
            tid = option[f'Turret{slot}Id']
            if not tid:
                continue
            if slot in overrides or tid not in mount_ids:
                raise ValueError('Ambiguous default stock mount')
            overrides[slot] = tid
    # ApplyCurrentMods compares against the original native root count.
    original_count = len(roots)
    additions = [(slot, tid) for slot, tid in overrides.items() if slot >= original_count]
    # Installed ApplyCurrentMods visits these slots in ascending order and
    # compares against the original root count even after an append.
    verified_append_inputs = {
        263: ((482,), {1: 155, 2: 725, 3: 155, 4: 185}),
        301: ((), {0: 597, 1: 160, 2: 104, 3: 160, 4: 160, 5: 970}),
        421: ((), {0: 871, 1: 875, 2: 880}),
        102: ((153, 154), {0: 154, 1: 155, 2: 725, **dict.fromkeys(range(3, 9), 160)}),
        172: ((178, 183, 249), {0: 178, 1: 183, 2: 249}),
    }
    verified_inputs = verified_append_inputs.get(unit_id) == (
        tuple(sorted(roots) if tied_override else roots), overrides)
    if tied_override and not verified_inputs:
        raise ValueError('Ambiguous native default mount order: unverified slot overrides')
    if len(additions) > 1 and not verified_inputs:
        # Dauphin: stock option 2204 puts the same empty root in both slots.
        # No native root is replaced and either order contributes no static mesh.
        if unit_id == 532 and not roots and overrides == {0: 160, 1: 160}:
            empty, = turrets[160]
            if (not empty.get('ModelFileName') and not empty['IsDynamicTurret']
                    and empty['ParentTurretId'] is None):
                return ()
        raise ValueError('Unverified ordering among multiple appended default mounts')
    for slot, tid in sorted(overrides.items()):
        turret, = turrets[tid]
        if turret['IsDynamicTurret'] or turret['ParentTurretId'] is not None:
            raise ValueError('Unverified default attachment')
        if slot < original_count:
            roots[slot] = tid
        else:
            roots.append(tid)
    return tuple(turrets[tid][0] for tid in roots)


# Visual identities only: no gameplay table or modification inference.
STOCK_ARTWORK_MODEL_KEYS = {196: 'DLC3_Tigr_Gibka'}
_ARTWORK_PREFABS = {
    196: (_DLC, 'DLC3/DLC3_Tigr_Gibka', 422834836992413633, (
        (-5984932305537413183, -3051640648612327487, -2094905875938292364),
        (-5984932305537413183, 4896805464681074625, -5649038506842337932),
        (-5984932305537413183, 1327414404854501313, 2506379160640212340),
    )),
}


def read_pinned_stock_artwork(requests, model_keys, *, on_error=None, cancelled=None, audit=None):
    """Bake exact authored artwork without consulting gameplay tables."""
    selected = [uid for uid in sorted(requests & _ARTWORK_PREFABS.keys())
                if isinstance(model_keys.get(uid), str)
                and _key(model_keys[uid]) == _key(STOCK_ARTWORK_MODEL_KEYS[uid])]
    if not selected or (cancelled is not None and cancelled()):
        return {}
    root = _addressables(None)
    if root is None:
        if on_error is not None:
            on_error('Stock unit asset directory not found')
        return {}
    from UnityPy import Environment
    from UnityPy.files import SerializedFile
    from UnityPy.streams import EndianBinaryReader
    from badata.resources.unity_bundle import Bundle, NodeStream

    grouped = defaultdict(list)
    for uid in selected:
        grouped[_ARTWORK_PREFABS[uid][0]].append(uid)
    result = {}
    errors = (OSError, ValueError, RuntimeError, LookupError, AttributeError, TypeError, EOFError, StructError, ArithmeticError)
    for filename, entries in grouped.items():
        try:
            with (bundle := Bundle(root / 'PC' / filename)).file:
                cab = _VARIANT_CABS[filename]
                node, = (node for node in bundle.nodes if node['name'] == cab)
                assets = SerializedFile(EndianBinaryReader(NodeStream(bundle, node)), Environment(), cab)
                for uid in entries:
                    if cancelled is not None and cancelled():
                        return result
                    _, stem, expected_root, expected_bindings = _ARTWORK_PREFABS[uid]
                    path = _PREFIX + stem + '.prefab'
                    prefab = assets.container[path]
                    name, bindings = _static_bindings(prefab)
                    if (prefab.path_id != expected_root or name != stem.rsplit('/', 1)[-1]
                            or tuple(bindings) != expected_bindings):
                        raise ValueError('Unexpected pinned stock artwork binding')
                    parts = read_rest_meshes(assets.objects, expected_root, name, bindings,
                                             lambda source: _rest_mesh_handler(bundle, source))
                    result[uid] = merge_unit_meshes(tuple(_convert(part) for part in parts))
                    if audit is not None:
                        audit(uid, 'authored-prefab', f'{path}: pinned artwork LOD0')
        except InterruptedError:
            raise
        except errors as exc:
            if on_error is not None:
                on_error(f'{filename}: {exc}')
    return result


def read_stock_prefab_meshes(model_keys, tables, *, on_error=None, cancelled=None, audit=None):
    """Load authored LOD0 by stock ID. Unproved external mounts do not activate geometry.

    The caller supplies verified stock tables. `audit`, if supplied, receives
    (unit_id, state, detail), distinguishing native prefab geometry and missing
    attachments without confusing either with a configured replay pose.
    """
    requested = {key for key in model_keys if type(key) is int}
    units = _group(tables['Units'], 'Id')
    by_model = defaultdict(list)
    for uid in sorted(requested):
        if len(units[uid]) != 1:
            continue
        unit, = units[uid]
        model = unit.get('ModelFileName')
        if unit.get('Type') not in (4, 8, 16, 32) or not model:
            continue
        key = _key(model)
        if unit.get('IsUnitModification'):
            variant = _EXPLICIT_VARIANTS.get(uid)
            if variant is not None and key == variant[0]:
                by_model[key, variant[1:3], True].append(uid)
        else:
            by_model[key, _PINNED_CARRIER_ALIASES.get((uid, key), ('', 0)), False].append(uid)
    if not by_model or (cancelled is not None and cancelled()):
        return {}
    root = _addressables(None)
    if root is None:
        return {}
    from UnityPy import Environment
    from UnityPy.files import SerializedFile
    from UnityPy.streams import EndianBinaryReader
    from badata.resources.unity_bundle import Bundle, NodeStream

    links = _group(tables['TurretUnits'], 'UnitId')
    turrets = _group(tables['Turrets'], 'Id')
    modifications = _group(tables['Modifications'], 'UnitId')
    options = _group(tables['Options'], 'ModificationId')
    result = {}
    candidates = defaultdict(list)
    errors = (OSError, ValueError, RuntimeError, LookupError, AttributeError, TypeError, StructError, ArithmeticError)
    with ExitStack() as stack:
        for filename in (_BASE, _DLC, _BALTIC):
            if cancelled is not None and cancelled():
                return result
            path = root / 'PC' / filename
            if not path.is_file():
                continue  # That stock bundle is not part of the local installation.
            try:
                bundle = Bundle(path)
                stack.enter_context(bundle.file)
                if filename == _BALTIC:
                    node, = (n for n in bundle.nodes if n['name'] == _BALTIC_CAB)
                else:
                    node, = (n for n in bundle.nodes if n['name'].startswith('CAB-') and '.' not in n['name'])
                assets = SerializedFile(EndianBinaryReader(NodeStream(bundle, node)), Environment(), node['name'])
                for path in assets.container:
                    if path.startswith(_PREFIX) and path.endswith('.prefab'):
                        parts = path[len(_PREFIX):-len('.prefab')].casefold().split('/')
                        if 'old' in parts[:-1]:
                            continue
                        for index in range(len(parts)):
                            candidates['/'.join(parts[index:])].append((bundle, assets, path, 'turrets' in parts[:-1]))
            except InterruptedError:
                raise
            except errors as exc:
                if on_error is not None:
                    on_error(f'{filename}: {exc}')
                return result  # An unreadable present bundle prevents proving candidate uniqueness.
        for (model, (alias_path, alias_id), explicit_variant), unit_ids in sorted(by_model.items()):
            if cancelled is not None and cancelled():
                return result
            lookup = alias_path.casefold() if alias_path else _CARRIER_PATHS.get(model, model)
            choices = [entry for entry in candidates[lookup] if not entry[3]]
            if len(choices) != 1:
                if audit is not None:
                    for uid in unit_ids:
                        audit(uid, 'unresolved-prefab', f'{model}: {len(choices)} candidates')
                continue
            (bundle, assets, path, _), = choices
            try:
                prefab = assets.container[path]
                expected_bundle = (_EXPLICIT_VARIANTS[unit_ids[0]][3] if explicit_variant
                                   else _PINNED_CARRIER_BUNDLES.get(alias_path, _BASE))
                if explicit_variant and assets.name != _VARIANT_CABS[expected_bundle]:
                    raise ValueError('Unexpected explicit stock variant CAB')
                if alias_path and (bundle.path.name != expected_bundle
                                   or path != _PREFIX + alias_path + '.prefab' or prefab.path_id != alias_id):
                    raise ValueError('Unexpected pinned stock carrier binding')
                placeholder = (unit_ids == [171] and model == 'placeholder5'
                               and bundle.path.name == _BASE and path == _PREFIX + 'PLACEHOLDER5.prefab'
                               and prefab.path_id == 6118542629663885582)
                name, bindings = ('PLACEHOLDER5', []) if placeholder else _static_bindings(prefab)
                game_state = _GAME_STATE_LOD0.get(unit_ids[0]) if len(unit_ids) == 1 else None
                if game_state is not None:
                    go_id, lod_id, expected, hidden = game_state
                    if (prefab.path_id != go_id or len(bindings) != len(expected)
                            or set(bindings) != {(lod_id, renderer, mesh) for renderer, mesh in expected}):
                        raise ValueError('Unexpected pinned game-state LOD0 bindings')
                    bindings = [row for row in bindings if row[1] != hidden]
                if name.casefold() != (lookup if alias_path else model).rsplit('/', 1)[-1]:
                    raise ValueError('Unexpected stock prefab name')
                lod1_fallback = False
                try:
                    if placeholder:
                        parts = _placeholder_parts(prefab, assets, root.parents[1] / 'Resources' / 'unity default resources')
                    else:
                        parts = read_rest_meshes(assets.objects, prefab.path_id, name, bindings,
                                                 lambda source: _rest_mesh_handler(bundle, source))
                except ValueError as exc:
                    spec = _LOD1_CARRIERS.get(unit_ids[0]) if len(unit_ids) == 1 else None
                    if (str(exc) == 'Expected a local prefab reference' and spec is not None
                            and (bundle.path.name, path, prefab.path_id) == (spec[0], _PREFIX + spec[1] + '.prefab', spec[2])):
                        _, lod1 = _static_bindings(prefab, lod_level=1)
                        if tuple(lod1) != spec[3]:
                            raise ValueError('Unexpected pinned carrier LOD1 bindings')
                        parts = read_rest_meshes(assets.objects, prefab.path_id, name, lod1,
                                                 lambda source: _rest_mesh_handler(bundle, source), lod_level=1)
                        lod1_fallback = True
                    elif (str(exc) != 'Expected a local prefab reference'
                            or bundle.path.name != _BASE or prefab.path_id != 5501832888440866077
                            or bindings != [(4005585419194680605, -5990548877310933731, 3402430473266622165)]):
                        raise
                    else:
                        # Exact M1288 raw chassis with a positively weighted null bone.
                        handler = _rest_mesh_handler(bundle, assets.objects[3402430473266622165].parse_as_object())
                        handler.process()
                        parts = [handler]
                base = merge_unit_meshes(_convert(part) for part in parts)
            except InterruptedError:
                raise
            except errors as exc:
                if on_error is not None:
                    on_error(f'{path}: {exc}')
                if audit is not None:
                    for uid in unit_ids:
                        audit(uid, 'unresolved-prefab', f'{path}: {exc}')
                continue
            bound_meshes = {mesh_id for _, _, mesh_id in bindings}
            for uid in unit_ids:
                if cancelled is not None and cancelled():
                    return result
                if explicit_variant:
                    result[uid] = base
                    if audit is not None:
                        audit(uid, 'authored-prefab', f'{path}: explicit replacement ID; active LOD0 only')
                    continue
                if lod1_fallback:
                    result[uid] = base
                    if audit is not None:
                        audit(uid, 'pinned-body-fallback',
                              f'{path}: exact same-prefab LOD1; LOD0 skin unresolved; attachment coverage unverified')
                    continue
                pinned = _BODIES.get(uid)
                if pinned is not None:
                    pinned_ids = pinned[1] if isinstance(pinned[1], tuple) else (pinned[1],)
                    if pinned[0] != bundle.path.name or not bound_meshes.issuperset(pinned_ids):
                        if audit is not None:
                            audit(uid, 'unresolved-prefab', f'{path}: active LOD0 omits pinned same-unit geometry')
                        continue
                mounted = []
                missing = []
                try:
                    defaults = _default_mounts(uid, links, turrets, modifications, options)
                    expected_assembly = {90: (131, 135), 172: (178, 183, 249),
                                         301: (597, 160, 104, 160, 160, 970),
                                         421: (871, 875, 880), 478: (248, 135)}.get(uid)
                    if expected_assembly is not None and tuple(t['Id'] for t in defaults) != expected_assembly:
                        raise ValueError('Unexpected pinned default assembly slots')
                    if uid in (102, 263):
                        expected_native = ((154, 155, 725, 160, 160, 160, 160, 160, 160) if uid == 102
                                           else (482, 155, 725, 155, 185))
                        if (tuple(t['Id'] for t in defaults) != expected_native
                                or any(t.get('ModelFileName') for t in defaults if t['Id'] in (160, 482))):
                            raise ValueError('Unexpected native helicopter assembly slots')
                    for slot, turret in enumerate(defaults):
                        mount_model = turret.get('ModelFileName')
                        native = _NATIVE_SLOT_MOUNTS.get((uid, slot))
                        if native is not None:
                            tid, carrier_id, body_id, script_id, anchor_id, reflected = native
                            model_key, mount_id, local_y, binding = _NATIVE_SLOT_ASSETS[tid]
                            if (turret['Id'] != tid or mount_model != model_key or prefab.path_id != carrier_id
                                    or bundle.path.name != _BASE):
                                raise ValueError('Unexpected native helicopter slot model')
                            (mount_bundle, mount_assets, mount_path, _), = candidates[_key(model_key)]
                            mount = mount_assets.container[mount_path]
                            if (mount_assets is not assets or mount.path_id != mount_id
                                    or mount_path != _PREFIX + model_key + '.prefab'):
                                raise ValueError('Unexpected native helicopter slot prefab')
                            mount_name, mount_bindings = _static_bindings(mount)
                            if tuple(mount_bindings) != (binding,):
                                raise ValueError('Unexpected native helicopter slot LOD0 binding')
                            rest = read_rest_meshes(
                                assets.objects, mount_id, mount_name, mount_bindings,
                                lambda source: _rest_mesh_handler(mount_bundle, source),
                                native_slot=(carrier_id, name, body_id, slot, script_id, anchor_id, local_y, reflected))
                            mounted.extend(_convert(part) for part in rest)
                            continue
                        if not mount_model:
                            continue  # No separate prefab; only active carrier parts are drawn.
                        tid = turret['Id']
                        mount_spec = _MOUNTS.get((uid, tid))
                        if mount_spec is None:
                            missing.append(f'{tid}:{mount_model} (mount basis unverified)')
                            continue
                        carrier_id, carrier_body, mount_id, mount_body, extra = mount_spec
                        mount_key = _key(mount_model)
                        if (uid, tid) in ((90, 131), (478, 248)) and mount_key == 'ru_bmd-2/ru_bmd_2_base_tower':
                            mount_key = 'ru_bmd-2/ru_bmd2_konkurs'  # Exact catalog alias.
                        if (uid, tid, mount_key) == (375, 799, 'us_lavl/us_lavl_m240'):
                            mount_key = 'us_lavl/us_lav_l_m240'  # Exact installed path for this catalog row.
                        (mount_bundle, mount_assets, mount_path, _), = [
                            entry for entry in candidates[mount_key] if entry[3]]
                        mount = mount_assets.container[mount_path]
                        if mount_assets is not assets or mount.path_id != mount_id or prefab.path_id != carrier_id:
                            raise ValueError('Unexpected default mount binding')
                        nested_only_name = {(172, 249): 'RU_BTR_D_Robot',
                                            (421, 880): 'US_M985_Rear_TOW'}.get((uid, tid))
                        if nested_only_name is not None:
                            nested_root = _local(mount).parse_as_object()
                            if (nested_root.m_Name != nested_only_name or not nested_root.m_IsActive
                                    or any(entry.component.deref().type.name == 'LODGroup'
                                           for entry in nested_root.m_Component)):
                                raise ValueError('Unexpected nested-only mount prefab root')
                            mount_name, mount_bindings = nested_root.m_Name, ()
                        else:
                            mount_name, mount_bindings = _static_bindings(mount)
                        expected_root = {
                            (102, 154): (-4783958581151159443, -4034240439464842387, 550141442534897836),
                            (90, 131): (-163213582858797683, -384370645128462963, 878011312500498483),
                            (478, 248): (-163213582858797683, -384370645128462963, 878011312500498483),
                            (172, 178): (-2142501442751798208, 785526485911233600, 4617352703265187485),
                            (301, 597): (860713474734019681, -4902160321838066591, -5752990229800487482),
                            (301, 970): (-5958864356105763009, -1214417235010369729, 6722303010174662086),
                            (421, 871): (-6941596384586594241, -1256011166930466753, 2637780740543293179),
                            (421, 875): (-7653749545855909480, -3513083766669213288, 6515564387305662203),
                        }.get((uid, tid), _PINNED_AMMO_ROOTS.get((uid, tid)))
                        if expected_root is not None and tuple(mount_bindings) != (expected_root,):
                            raise ValueError('Unexpected pinned default mount root LOD0 binding')
                        rest = read_rest_meshes(assets.objects, mount_id, mount_name, (*mount_bindings, *extra),
                                                lambda source: _rest_mesh_handler(mount_bundle, source),
                                                mounted_on=(carrier_id, name, carrier_body, mount_body))
                        mounted.extend(_convert(part) for part in rest)
                    result[uid] = merge_unit_meshes((base, *mounted)) if mounted else base
                except InterruptedError:
                    raise
                except errors as exc:
                    missing.append(str(exc))
                    result[uid] = base
                if audit is not None:
                    state = 'unresolved-mount' if missing else 'verified-default' if mounted else 'authored-prefab'
                    detail = 'active authored built-in mesh instances' if placeholder else 'active LOD0'
                    audit(uid, state, f'{path}: ' + ('; '.join(missing) if missing else detail))
    return result
