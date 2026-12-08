"""HumanReach 500 master list: 500 major US consumer-facing brands in 16 industry groups.

Rules used to build it
- Official US brand websites only (homepage URL = the brand's own domain).
- One entry per support operation: sister brands that share one customer-service operation
  (e.g. Old Navy / Banana Republic under Gap, Budget / Avis, Hotels.com / Expedia) are not
  listed separately. Every entry has a unique registrable domain (enforced by tests and the DB).
- National brands only; no unrelated regional businesses (regulated utilities are regional by
  nature and are included as the largest US consumer utilities).
- The 10 Phase 1 brands keep their existing names, industries and URLs and are never re-crawled.

Within each group, brands are listed roughly by size / consumer reach. `master_rank` interleaves
the groups round-robin so every batch of 10 covers several industries.
"""
from __future__ import annotations

import re

INDUSTRY_GROUPS = [
    "Retail and department stores", "E-commerce and marketplaces", "Airlines and travel",
    "Banks and financial services", "Insurance", "Telecommunications", "Internet and technology",
    "Streaming and entertainment", "Restaurants and food delivery", "Hotels and hospitality", "Automotive",
    "Healthcare and pharmacy", "Utilities", "Home improvement", "Consumer electronics", "Delivery and logistics",
]

# Phase 1 brand name -> industry group (their stored `industry` values are kept unchanged).
PHASE1_GROUP = {
    "Walmart": "Retail and department stores", "Target": "Retail and department stores",
    "Amazon": "E-commerce and marketplaces", "Best Buy": "Consumer electronics",
    "Delta Air Lines": "Airlines and travel", "Verizon": "Telecommunications", "AT&T": "Telecommunications",
    "Bank of America": "Banks and financial services", "State Farm": "Insurance",
    "Netflix": "Streaming and entertainment",
}

_RAW: dict[str, list[tuple[str, str]]] = {
    "Retail and department stores": [
        ("Walmart", "https://www.walmart.com/"), ("Target", "https://www.target.com/"),
        ("Costco", "https://www.costco.com/"), ("Kroger", "https://www.kroger.com/"),
        ("Macy's", "https://www.macys.com/"), ("Kohl's", "https://www.kohls.com/"),
        ("Nordstrom", "https://www.nordstrom.com/"), ("JCPenney", "https://www.jcpenney.com/"),
        ("Sam's Club", "https://www.samsclub.com/"), ("Dollar General", "https://www.dollargeneral.com/"),
        ("Dollar Tree", "https://www.dollartree.com/"), ("T.J. Maxx", "https://tjmaxx.tjx.com/"),
        ("Ross Dress for Less", "https://www.rossstores.com/"), ("Burlington", "https://www.burlington.com/"),
        ("Dillard's", "https://www.dillards.com/"), ("BJ's Wholesale Club", "https://www.bjs.com/"),
        ("Publix", "https://www.publix.com/"), ("Albertsons", "https://www.albertsons.com/"),
        ("H-E-B", "https://www.heb.com/"), ("Meijer", "https://www.meijer.com/"),
        ("Aldi", "https://www.aldi.us/"), ("Trader Joe's", "https://www.traderjoes.com/"),
        ("Nike", "https://www.nike.com/"), ("Gap", "https://www.gap.com/"),
        ("Dick's Sporting Goods", "https://www.dickssportinggoods.com/"), ("Ulta Beauty", "https://www.ulta.com/"),
        ("Sephora", "https://www.sephora.com/"), ("Bath & Body Works", "https://www.bathandbodyworks.com/"),
        ("Foot Locker", "https://www.footlocker.com/"), ("Petco", "https://www.petco.com/"),
        ("PetSmart", "https://www.petsmart.com/"), ("Michaels", "https://www.michaels.com/"),
        ("Tractor Supply", "https://www.tractorsupply.com/"), ("Five Below", "https://www.fivebelow.com/"),
    ],
    "E-commerce and marketplaces": [
        ("Amazon", "https://www.amazon.com/"), ("eBay", "https://www.ebay.com/"),
        ("Etsy", "https://www.etsy.com/"), ("Wayfair", "https://www.wayfair.com/"),
        ("Chewy", "https://www.chewy.com/"), ("Temu", "https://www.temu.com/"),
        ("Shein", "https://us.shein.com/"), ("Zappos", "https://www.zappos.com/"),
        ("QVC", "https://www.qvc.com/"), ("Newegg", "https://www.newegg.com/"),
        ("Overstock", "https://www.overstock.com/"), ("Poshmark", "https://poshmark.com/"),
        ("Mercari", "https://www.mercari.com/"), ("OfferUp", "https://offerup.com/"),
        ("AliExpress", "https://www.aliexpress.us/"), ("Groupon", "https://www.groupon.com/"),
        ("Rakuten", "https://www.rakuten.com/"), ("StockX", "https://stockx.com/"),
        ("ThredUp", "https://www.thredup.com/"), ("The RealReal", "https://www.therealreal.com/"),
        ("Shutterfly", "https://www.shutterfly.com/"), ("Vistaprint", "https://www.vistaprint.com/"),
        ("1-800-Flowers", "https://www.1800flowers.com/"), ("Fanatics", "https://www.fanatics.com/"),
        ("Stitch Fix", "https://www.stitchfix.com/"), ("Back Market", "https://www.backmarket.com/"),
        ("Wish", "https://www.wish.com/"), ("Revolve", "https://www.revolve.com/"),
        ("Edible Arrangements", "https://www.ediblearrangements.com/"), ("Craigslist", "https://www.craigslist.org/"),
    ],
    "Airlines and travel": [
        ("Delta Air Lines", "https://www.delta.com/"), ("American Airlines", "https://www.aa.com/"),
        ("United Airlines", "https://www.united.com/"), ("Southwest Airlines", "https://www.southwest.com/"),
        ("Alaska Airlines", "https://www.alaskaair.com/"), ("JetBlue", "https://www.jetblue.com/"),
        ("Spirit Airlines", "https://www.spirit.com/"), ("Frontier Airlines", "https://www.flyfrontier.com/"),
        ("Hawaiian Airlines", "https://www.hawaiianairlines.com/"), ("Allegiant Air", "https://www.allegiantair.com/"),
        ("Sun Country Airlines", "https://www.suncountry.com/"), ("Breeze Airways", "https://www.flybreeze.com/"),
        ("Expedia", "https://www.expedia.com/"), ("Booking.com", "https://www.booking.com/"),
        ("Priceline", "https://www.priceline.com/"), ("Kayak", "https://www.kayak.com/"),
        ("Tripadvisor", "https://www.tripadvisor.com/"), ("Hopper", "https://www.hopper.com/"),
        ("Amtrak", "https://www.amtrak.com/"), ("Greyhound", "https://www.greyhound.com/"),
        ("Hertz", "https://www.hertz.com/"), ("Enterprise Rent-A-Car", "https://www.enterprise.com/"),
        ("Avis", "https://www.avis.com/"), ("Sixt", "https://www.sixt.com/"),
        ("Turo", "https://turo.com/"), ("Uber", "https://www.uber.com/"),
        ("Lyft", "https://www.lyft.com/"), ("Carnival Cruise Line", "https://www.carnival.com/"),
        ("Royal Caribbean", "https://www.royalcaribbean.com/"), ("Norwegian Cruise Line", "https://www.ncl.com/"),
        ("Princess Cruises", "https://www.princess.com/"), ("CheapOair", "https://www.cheapoair.com/"),
    ],
    "Banks and financial services": [
        ("Bank of America", "https://www.bankofamerica.com/"), ("Chase", "https://www.chase.com/"),
        ("Wells Fargo", "https://www.wellsfargo.com/"), ("Citi", "https://www.citi.com/"),
        ("Capital One", "https://www.capitalone.com/"), ("U.S. Bank", "https://www.usbank.com/"),
        ("PNC Bank", "https://www.pnc.com/"), ("Truist", "https://www.truist.com/"),
        ("TD Bank", "https://www.td.com/us/en/personal-banking"), ("American Express", "https://www.americanexpress.com/"),
        ("Discover", "https://www.discover.com/"), ("Ally Bank", "https://www.ally.com/"),
        ("USAA", "https://www.usaa.com/"), ("Navy Federal Credit Union", "https://www.navyfederal.org/"),
        ("Citizens Bank", "https://www.citizensbank.com/"), ("Fifth Third Bank", "https://www.53.com/"),
        ("KeyBank", "https://www.key.com/"), ("Huntington Bank", "https://www.huntington.com/"),
        ("Regions Bank", "https://www.regions.com/"), ("M&T Bank", "https://www.mtb.com/"),
        ("Charles Schwab", "https://www.schwab.com/"), ("Fidelity Investments", "https://www.fidelity.com/"),
        ("Vanguard", "https://investor.vanguard.com/"), ("PayPal", "https://www.paypal.com/"),
        ("Chime", "https://www.chime.com/"), ("SoFi", "https://www.sofi.com/"),
        ("Robinhood", "https://robinhood.com/"), ("Synchrony", "https://www.synchrony.com/"),
        ("Cash App", "https://cash.app/"), ("H&R Block", "https://www.hrblock.com/"),
        ("TurboTax", "https://turbotax.intuit.com/"), ("Experian", "https://www.experian.com/"),
        ("Equifax", "https://www.equifax.com/"), ("TransUnion", "https://www.transunion.com/"),
        ("Western Union", "https://www.westernunion.com/"), ("Rocket Mortgage", "https://www.rocketmortgage.com/"),
    ],
    "Insurance": [
        ("State Farm", "https://www.statefarm.com/"), ("GEICO", "https://www.geico.com/"),
        ("Progressive", "https://www.progressive.com/"), ("Allstate", "https://www.allstate.com/"),
        ("Liberty Mutual", "https://www.libertymutual.com/"), ("Farmers Insurance", "https://www.farmers.com/"),
        ("Nationwide", "https://www.nationwide.com/"), ("Travelers", "https://www.travelers.com/"),
        ("American Family Insurance", "https://www.amfam.com/"), ("Erie Insurance", "https://www.erieinsurance.com/"),
        ("Auto-Owners Insurance", "https://www.auto-owners.com/"), ("The Hartford", "https://www.thehartford.com/"),
        ("Chubb", "https://www.chubb.com/"), ("MetLife", "https://www.metlife.com/"),
        ("Prudential", "https://www.prudential.com/"), ("New York Life", "https://www.newyorklife.com/"),
        ("Northwestern Mutual", "https://www.northwesternmutual.com/"), ("MassMutual", "https://www.massmutual.com/"),
        ("Lemonade", "https://www.lemonade.com/"), ("Root Insurance", "https://www.joinroot.com/"),
        ("Kemper", "https://www.kemper.com/"), ("Mercury Insurance", "https://www.mercuryinsurance.com/"),
        ("The General", "https://www.thegeneral.com/"), ("Aflac", "https://www.aflac.com/"),
        ("Lincoln Financial", "https://www.lincolnfinancial.com/"), ("Guardian Life", "https://www.guardianlife.com/"),
        ("Pacific Life", "https://www.pacificlife.com/"), ("Transamerica", "https://www.transamerica.com/"),
        ("COUNTRY Financial", "https://www.countryfinancial.com/"), ("Hippo Insurance", "https://www.hippo.com/"),
        ("Assurant", "https://www.assurant.com/"),
    ],
    "Telecommunications": [
        ("Verizon", "https://www.verizon.com/"), ("AT&T", "https://www.att.com/"),
        ("T-Mobile", "https://www.t-mobile.com/"), ("Xfinity", "https://www.xfinity.com/"),
        ("Spectrum", "https://www.spectrum.com/"), ("Cox Communications", "https://www.cox.com/"),
        ("Optimum", "https://www.optimum.com/"), ("Frontier Communications", "https://frontier.com/"),
        ("CenturyLink", "https://www.centurylink.com/"), ("Brightspeed", "https://www.brightspeed.com/"),
        ("Kinetic by Windstream", "https://www.windstream.com/"), ("Mediacom", "https://mediacomcable.com/"),
        ("WOW!", "https://www.wowway.com/"), ("Boost Mobile", "https://www.boostmobile.com/"),
        ("UScellular", "https://www.uscellular.com/"), ("Mint Mobile", "https://www.mintmobile.com/"),
        ("Consumer Cellular", "https://www.consumercellular.com/"), ("DIRECTV", "https://www.directv.com/"),
        ("DISH Network", "https://www.dish.com/"), ("Starlink", "https://www.starlink.com/"),
        ("HughesNet", "https://www.hughesnet.com/"), ("Viasat", "https://www.viasat.com/"),
        ("Ziply Fiber", "https://ziplyfiber.com/"), ("Astound Broadband", "https://www.astound.com/"),
        ("Sparklight", "https://www.sparklight.com/"), ("altafiber", "https://www.altafiber.com/"),
        ("TDS Telecom", "https://tdstelecom.com/"), ("Cricket Wireless", "https://www.cricketwireless.com/"),
        ("Google Fi Wireless", "https://fi.google/"), ("Ting Internet", "https://ting.com/"),
        ("Hotwire Communications", "https://www.hotwirecommunication.com/"),
    ],
    "Internet and technology": [
        ("Google", "https://www.google.com/"), ("Microsoft", "https://www.microsoft.com/"),
        ("Meta (Facebook)", "https://www.facebook.com/"), ("X (Twitter)", "https://x.com/"),
        ("LinkedIn", "https://www.linkedin.com/"), ("Snapchat", "https://www.snapchat.com/"),
        ("TikTok", "https://www.tiktok.com/"), ("Pinterest", "https://www.pinterest.com/"),
        ("Reddit", "https://www.reddit.com/"), ("Yahoo", "https://www.yahoo.com/"),
        ("Dropbox", "https://www.dropbox.com/"), ("Zoom", "https://www.zoom.com/"),
        ("Adobe", "https://www.adobe.com/"), ("Norton", "https://us.norton.com/"),
        ("McAfee", "https://www.mcafee.com/"), ("GoDaddy", "https://www.godaddy.com/"),
        ("Squarespace", "https://www.squarespace.com/"), ("Wix", "https://www.wix.com/"),
        ("Match.com", "https://www.match.com/"), ("Tinder", "https://tinder.com/"),
        ("Bumble", "https://bumble.com/"), ("Duolingo", "https://www.duolingo.com/"),
        ("Grammarly", "https://www.grammarly.com/"), ("Canva", "https://www.canva.com/"),
        ("Nextdoor", "https://nextdoor.com/"), ("Yelp", "https://www.yelp.com/"),
        ("Ancestry", "https://www.ancestry.com/"), ("Life360", "https://www.life360.com/"),
        ("Discord", "https://discord.com/"), ("OpenAI (ChatGPT)", "https://openai.com/"),
        ("NordVPN", "https://nordvpn.com/"), ("Chegg", "https://www.chegg.com/"),
    ],
    "Streaming and entertainment": [
        ("Netflix", "https://www.netflix.com/"), ("Disney+", "https://www.disneyplus.com/"),
        ("Hulu", "https://www.hulu.com/"), ("HBO Max", "https://www.hbomax.com/"),
        ("Paramount+", "https://www.paramountplus.com/"), ("Peacock", "https://www.peacocktv.com/"),
        ("YouTube", "https://www.youtube.com/"), ("Spotify", "https://www.spotify.com/"),
        ("SiriusXM", "https://www.siriusxm.com/"), ("Pandora", "https://www.pandora.com/"),
        ("Sling TV", "https://www.sling.com/"), ("Fubo", "https://www.fubo.tv/"),
        ("Philo", "https://www.philo.com/"), ("ESPN", "https://www.espn.com/"),
        ("Crunchyroll", "https://www.crunchyroll.com/"), ("Starz", "https://www.starz.com/"),
        ("AMC+", "https://www.amcplus.com/"), ("Tubi", "https://tubitv.com/"),
        ("Pluto TV", "https://pluto.tv/"), ("Audible", "https://www.audible.com/"),
        ("Ticketmaster", "https://www.ticketmaster.com/"), ("StubHub", "https://www.stubhub.com/"),
        ("SeatGeek", "https://seatgeek.com/"), ("AMC Theatres", "https://www.amctheatres.com/"),
        ("Regal Cinemas", "https://www.regmovies.com/"), ("Cinemark", "https://www.cinemark.com/"),
        ("Fandango", "https://www.fandango.com/"), ("Electronic Arts", "https://www.ea.com/"),
        ("Epic Games", "https://www.epicgames.com/"), ("Steam", "https://store.steampowered.com/"),
        ("Roblox", "https://www.roblox.com/"), ("Twitch", "https://www.twitch.tv/"),
    ],
    "Restaurants and food delivery": [
        ("McDonald's", "https://www.mcdonalds.com/"), ("Starbucks", "https://www.starbucks.com/"),
        ("Chick-fil-A", "https://www.chick-fil-a.com/"), ("Taco Bell", "https://www.tacobell.com/"),
        ("Wendy's", "https://www.wendys.com/"), ("Burger King", "https://www.bk.com/"),
        ("Subway", "https://www.subway.com/"), ("Dunkin'", "https://www.dunkindonuts.com/"),
        ("Domino's", "https://www.dominos.com/"), ("Pizza Hut", "https://www.pizzahut.com/"),
        ("Papa Johns", "https://www.papajohns.com/"), ("Chipotle", "https://www.chipotle.com/"),
        ("Panera Bread", "https://www.panerabread.com/"), ("Sonic Drive-In", "https://www.sonicdrivein.com/"),
        ("KFC", "https://www.kfc.com/"), ("Popeyes", "https://www.popeyes.com/"),
        ("Arby's", "https://www.arbys.com/"), ("Jack in the Box", "https://www.jackinthebox.com/"),
        ("Dairy Queen", "https://www.dairyqueen.com/"), ("Panda Express", "https://www.pandaexpress.com/"),
        ("Olive Garden", "https://www.olivegarden.com/"), ("Applebee's", "https://www.applebees.com/"),
        ("Chili's", "https://www.chilis.com/"), ("Denny's", "https://www.dennys.com/"),
        ("IHOP", "https://www.ihop.com/"), ("Cracker Barrel", "https://www.crackerbarrel.com/"),
        ("Texas Roadhouse", "https://www.texasroadhouse.com/"), ("Buffalo Wild Wings", "https://www.buffalowildwings.com/"),
        ("DoorDash", "https://www.doordash.com/"), ("Grubhub", "https://www.grubhub.com/"),
        ("Instacart", "https://www.instacart.com/"), ("Gopuff", "https://www.gopuff.com/"),
        ("HelloFresh", "https://www.hellofresh.com/"),
    ],
    "Hotels and hospitality": [
        ("Marriott", "https://www.marriott.com/"), ("Hilton", "https://www.hilton.com/"),
        ("Hyatt", "https://www.hyatt.com/"), ("IHG Hotels & Resorts", "https://www.ihg.com/"),
        ("Wyndham Hotels", "https://www.wyndhamhotels.com/"), ("Choice Hotels", "https://www.choicehotels.com/"),
        ("Best Western", "https://www.bestwestern.com/"), ("Radisson Hotels", "https://www.radissonhotels.com/"),
        ("Accor", "https://all.accor.com/"), ("Four Seasons", "https://www.fourseasons.com/"),
        ("MGM Resorts", "https://www.mgmresorts.com/"), ("Caesars Entertainment", "https://www.caesars.com/"),
        ("Wynn Las Vegas", "https://www.wynnlasvegas.com/"), ("Walt Disney World", "https://disneyworld.disney.go.com/"),
        ("Universal Orlando", "https://www.universalorlando.com/"), ("Six Flags", "https://www.sixflags.com/"),
        ("SeaWorld", "https://seaworld.com/"), ("Great Wolf Lodge", "https://www.greatwolf.com/"),
        ("Airbnb", "https://www.airbnb.com/"), ("Vrbo", "https://www.vrbo.com/"),
        ("Extended Stay America", "https://www.extendedstayamerica.com/"), ("Motel 6", "https://www.motel6.com/"),
        ("Red Roof", "https://www.redroof.com/"), ("Omni Hotels", "https://www.omnihotels.com/"),
        ("Loews Hotels", "https://www.loewshotels.com/"), ("Sonesta", "https://www.sonesta.com/"),
        ("Drury Hotels", "https://www.druryhotels.com/"), ("Celebrity Cruises", "https://www.celebritycruises.com/"),
        ("Hard Rock Hotels", "https://www.hardrockhotels.com/"), ("Margaritaville Resorts", "https://www.margaritavilleresorts.com/"),
        ("Kalahari Resorts", "https://www.kalahariresorts.com/"),
    ],
    "Automotive": [
        ("Ford", "https://www.ford.com/"), ("Chevrolet", "https://www.chevrolet.com/"),
        ("Toyota", "https://www.toyota.com/"), ("Honda", "https://automobiles.honda.com/"),
        ("Nissan", "https://www.nissanusa.com/"), ("Hyundai", "https://www.hyundaiusa.com/"),
        ("Kia", "https://www.kia.com/us/en"), ("Subaru", "https://www.subaru.com/"),
        ("Mazda", "https://www.mazdausa.com/"), ("Volkswagen", "https://www.vw.com/"),
        ("BMW", "https://www.bmwusa.com/"), ("Mercedes-Benz", "https://www.mbusa.com/"),
        ("Audi", "https://www.audiusa.com/"), ("Lexus", "https://www.lexus.com/"),
        ("Tesla", "https://www.tesla.com/"), ("Jeep", "https://www.jeep.com/"),
        ("Ram Trucks", "https://www.ramtrucks.com/"), ("GMC", "https://www.gmc.com/"),
        ("Cadillac", "https://www.cadillac.com/"), ("Volvo Cars", "https://www.volvocars.com/us/"),
        ("Rivian", "https://rivian.com/"), ("CarMax", "https://www.carmax.com/"),
        ("Carvana", "https://www.carvana.com/"), ("AutoZone", "https://www.autozone.com/"),
        ("O'Reilly Auto Parts", "https://www.oreillyauto.com/"), ("Advance Auto Parts", "https://shop.advanceautoparts.com/"),
        ("NAPA Auto Parts", "https://www.napaonline.com/"), ("Jiffy Lube", "https://www.jiffylube.com/"),
        ("Valvoline Instant Oil Change", "https://www.vioc.com/"), ("Discount Tire", "https://www.discounttire.com/"),
        ("Goodyear", "https://www.goodyear.com/"), ("Safelite", "https://www.safelite.com/"),
        ("AAA", "https://www.aaa.com/"), ("Harley-Davidson", "https://www.harley-davidson.com/"),
    ],
    "Healthcare and pharmacy": [
        ("CVS Pharmacy", "https://www.cvs.com/"), ("Walgreens", "https://www.walgreens.com/"),
        ("UnitedHealthcare", "https://www.uhc.com/"), ("Aetna", "https://www.aetna.com/"),
        ("Cigna Healthcare", "https://www.cigna.com/"), ("Humana", "https://www.humana.com/"),
        ("Anthem Blue Cross Blue Shield", "https://www.anthem.com/"), ("Kaiser Permanente", "https://healthy.kaiserpermanente.org/"),
        ("Blue Cross Blue Shield Association", "https://www.bcbs.com/"), ("Ambetter Health", "https://www.ambetterhealth.com/"),
        ("Molina Healthcare", "https://www.molinahealthcare.com/"), ("Oscar Health", "https://www.hioscar.com/"),
        ("Express Scripts", "https://www.express-scripts.com/"), ("Optum Rx", "https://www.optumrx.com/"),
        ("GoodRx", "https://www.goodrx.com/"), ("Teladoc Health", "https://www.teladochealth.com/"),
        ("Labcorp", "https://www.labcorp.com/"), ("Quest Diagnostics", "https://www.questdiagnostics.com/"),
        ("One Medical", "https://www.onemedical.com/"), ("Hims & Hers", "https://www.hims.com/"),
        ("Ro", "https://ro.co/"), ("Zocdoc", "https://www.zocdoc.com/"),
        ("1-800 Contacts", "https://www.1800contacts.com/"), ("Warby Parker", "https://www.warbyparker.com/"),
        ("LensCrafters", "https://www.lenscrafters.com/"), ("Mayo Clinic", "https://www.mayoclinic.org/"),
        ("Cleveland Clinic", "https://my.clevelandclinic.org/"), ("HCA Healthcare", "https://hcahealthcare.com/"),
        ("Walmart Pharmacy", ""),  # same support operation as Walmart: excluded below
        ("Medicare.gov", ""),      # government program, not a brand: excluded below
        ("Invisalign", "https://www.invisalign.com/"), ("Planet Fitness", "https://www.planetfitness.com/"),
        ("WeightWatchers", "https://www.weightwatchers.com/"), ("Costco Pharmacy", ""),  # excluded below
    ],
    "Utilities": [
        ("Duke Energy", "https://www.duke-energy.com/"), ("Pacific Gas and Electric (PG&E)", "https://www.pge.com/"),
        ("Southern California Edison", "https://www.sce.com/"), ("Con Edison", "https://www.coned.com/"),
        ("Dominion Energy", "https://www.dominionenergy.com/"), ("Georgia Power", "https://www.georgiapower.com/"),
        ("Florida Power & Light", "https://www.fpl.com/"), ("Xcel Energy", "https://www.xcelenergy.com/"),
        ("Entergy", "https://www.entergy.com/"), ("American Electric Power (AEP)", "https://www.aep.com/"),
        ("ComEd", "https://www.comed.com/"), ("PECO", "https://www.peco.com/"),
        ("DTE Energy", "https://www.dteenergy.com/"), ("Consumers Energy", "https://www.consumersenergy.com/"),
        ("National Grid (US)", "https://www.nationalgridus.com/"), ("Eversource", "https://www.eversource.com/"),
        ("PSE&G", "https://nj.pseg.com/"), ("Ameren", "https://www.ameren.com/"),
        ("CenterPoint Energy", "https://www.centerpointenergy.com/"), ("TXU Energy", "https://www.txu.com/"),
        ("Reliant Energy", "https://www.reliant.com/"), ("San Diego Gas & Electric", "https://www.sdge.com/"),
        ("SoCalGas", "https://www.socalgas.com/"), ("Puget Sound Energy", "https://www.pse.com/"),
        ("Arizona Public Service (APS)", "https://www.aps.com/"), ("NV Energy", "https://www.nvenergy.com/"),
        ("Evergy", "https://www.evergy.com/"), ("FirstEnergy", "https://www.firstenergycorp.com/"),
        ("PPL Electric Utilities", "https://www.pplelectric.com/"), ("Atmos Energy", "https://www.atmosenergy.com/"),
        ("American Water", "https://www.amwater.com/"), ("Waste Management", "https://www.wm.com/"),
        ("Republic Services", "https://www.republicservices.com/"),
    ],
    "Home improvement": [
        ("The Home Depot", "https://www.homedepot.com/"), ("Lowe's", "https://www.lowes.com/"),
        ("Menards", "https://www.menards.com/"), ("Ace Hardware", "https://www.acehardware.com/"),
        ("True Value", "https://www.truevalue.com/"), ("Sherwin-Williams", "https://www.sherwin-williams.com/"),
        ("Floor & Decor", "https://www.flooranddecor.com/"), ("Harbor Freight Tools", "https://www.harborfreight.com/"),
        ("Northern Tool", "https://www.northerntool.com/"), ("Angi", "https://www.angi.com/"),
        ("Thumbtack", "https://www.thumbtack.com/"), ("Houzz", "https://www.houzz.com/"),
        ("Terminix", "https://www.terminix.com/"), ("Orkin", "https://www.orkin.com/"),
        ("ADT", "https://www.adt.com/"), ("Vivint", "https://www.vivint.com/"),
        ("SimpliSafe", "https://simplisafe.com/"), ("Kohler", "https://www.kohler.com/"),
        ("Moen", "https://www.moen.com/"), ("La-Z-Boy", "https://www.la-z-boy.com/"),
        ("Ashley Furniture", "https://www.ashleyfurniture.com/"), ("Rooms To Go", "https://www.roomstogo.com/"),
        ("Mattress Firm", "https://www.mattressfirm.com/"), ("Sleep Number", "https://www.sleepnumber.com/"),
        ("IKEA", "https://www.ikea.com/us/en/"), ("Williams-Sonoma", "https://www.williams-sonoma.com/"),
        ("Crate & Barrel", "https://www.crateandbarrel.com/"), ("The Container Store", "https://www.containerstore.com/"),
        ("Sears Home Services", "https://www.searshomeservices.com/"), ("Roto-Rooter", "https://www.rotorooter.com/"),
        ("Andersen Windows", "https://www.andersenwindows.com/"), ("Behr", "https://www.behr.com/"),
        ("Benjamin Moore", "https://www.benjaminmoore.com/"),
    ],
    "Consumer electronics": [
        ("Best Buy", "https://www.bestbuy.com/"), ("Apple", "https://www.apple.com/"),
        ("Samsung", "https://www.samsung.com/us/"), ("Dell", "https://www.dell.com/"),
        ("HP", "https://www.hp.com/"), ("Lenovo", "https://www.lenovo.com/us/en/"),
        ("Sony", "https://electronics.sony.com/"), ("LG Electronics", "https://www.lg.com/us/"),
        ("Bose", "https://www.bose.com/"), ("Sonos", "https://www.sonos.com/"),
        ("Logitech", "https://www.logitech.com/"), ("GoPro", "https://gopro.com/"),
        ("Canon USA", "https://www.usa.canon.com/"), ("Nikon USA", "https://www.nikonusa.com/"),
        ("Garmin", "https://www.garmin.com/"), ("Vizio", "https://www.vizio.com/"),
        ("TCL", "https://www.tcl.com/us/en"), ("Roku", "https://www.roku.com/"),
        ("Ring", "https://ring.com/"), ("Dyson", "https://www.dyson.com/"),
        ("iRobot", "https://www.irobot.com/"), ("ASUS", "https://www.asus.com/us/"),
        ("Acer", "https://www.acer.com/us-en"), ("Razer", "https://www.razer.com/"),
        ("Micro Center", "https://www.microcenter.com/"), ("B&H Photo", "https://www.bhphotovideo.com/"),
        ("Anker", "https://www.anker.com/"), ("Whirlpool", "https://www.whirlpool.com/"),
        ("GE Appliances", "https://www.geappliances.com/"), ("Nintendo", "https://www.nintendo.com/"),
        ("PlayStation", "https://www.playstation.com/"), ("Peloton", "https://www.onepeloton.com/"),
        ("JBL", "https://www.jbl.com/"),
    ],
    "Delivery and logistics": [
        ("UPS", "https://www.ups.com/"), ("FedEx", "https://www.fedex.com/"),
        ("USPS", "https://www.usps.com/"), ("DHL", "https://www.dhl.com/us-en/home.html"),
        ("OnTrac", "https://www.ontrac.com/"), ("U-Haul", "https://www.uhaul.com/"),
        ("Penske Truck Rental", "https://www.pensketruckrental.com/"), ("Budget Truck Rental", "https://www.budgettruck.com/"),
        ("Ryder", "https://www.ryder.com/"), ("PODS", "https://www.pods.com/"),
        ("Two Men and a Truck", "https://twomenandatruck.com/"), ("Allied Van Lines", "https://www.allied.com/"),
        ("North American Van Lines", "https://www.northamerican.com/"), ("U-Pack", "https://www.upack.com/"),
        ("Shipt", "https://www.shipt.com/"), ("Roadie", "https://www.roadie.com/"),
        ("TaskRabbit", "https://www.taskrabbit.com/"), ("Pitney Bowes", "https://www.pitneybowes.com/us"),
        ("Stamps.com", "https://www.stamps.com/"), ("Veho", "https://shipveho.com/"),
        ("Public Storage", "https://www.publicstorage.com/"), ("Extra Space Storage", "https://www.extraspace.com/"),
        ("CubeSmart", "https://www.cubesmart.com/"), ("Dolly", "https://dolly.com/"),
        ("The UPS Store", ""),  # same support operation as UPS: excluded below
        ("Uber Eats", ""),       # same support operation as Uber: excluded below
        ("Pirate Ship", "https://www.pirateship.com/"), ("ShipBob", "https://www.shipbob.com/"),
        ("Sendle", "https://www.sendle.com/"), ("GoShare", "https://goshare.co/"),
    ],
}

# Additional candidates (assigned to their industry group). The round-robin order caps the list at 500;
# lower-ranked candidates become the reserve.
_EXTRA: dict[str, list[tuple[str, str]]] = {
    "Retail and department stores": [
        ("Belk", "https://www.belk.com/"), ("Saks Fifth Avenue", "https://www.saksfifthavenue.com/"),
        ("Hy-Vee", "https://www.hy-vee.com/"), ("Wegmans", "https://www.wegmans.com/"),
        ("Staples", "https://www.staples.com/"), ("Office Depot", "https://www.officedepot.com/"),
        ("GameStop", "https://www.gamestop.com/"), ("Barnes & Noble", "https://www.barnesandnoble.com/"),
        ("REI", "https://www.rei.com/"), ("Academy Sports + Outdoors", "https://www.academy.com/"),
        ("Victoria's Secret", "https://www.victoriassecret.com/"), ("American Eagle", "https://www.ae.com/"),
        ("Hobby Lobby", "https://www.hobbylobby.com/"), ("Lululemon", "https://shop.lululemon.com/"),
    ],
    "Banks and financial services": [
        ("Marcus by Goldman Sachs", "https://www.marcus.com/"), ("E*TRADE", "https://us.etrade.com/"),
        ("Edward Jones", "https://www.edwardjones.com/"), ("PenFed Credit Union", "https://www.penfed.org/"),
        ("Santander Bank", "https://www.santanderbank.com/"), ("MoneyGram", "https://www.moneygram.com/"),
    ],
    "Insurance": [
        ("Esurance by Allstate", ""),  # merged into Allstate: excluded below
    ],
    "Automotive": [
        ("Pep Boys", "https://www.pepboys.com/"), ("Midas", "https://www.midas.com/"),
        ("Kelley Blue Book", "https://www.kbb.com/"), ("Cars.com", "https://www.cars.com/"),
        ("CarGurus", "https://www.cargurus.com/"), ("AutoNation", "https://www.autonation.com/"),
    ],
    "Restaurants and food delivery": [
        ("Five Guys", "https://www.fiveguys.com/"), ("Shake Shack", "https://shakeshack.com/"),
        ("Wingstop", "https://www.wingstop.com/"), ("Little Caesars", "https://littlecaesars.com/"),
        ("Jersey Mike's", "https://www.jerseymikes.com/"), ("Jimmy John's", "https://www.jimmyjohns.com/"),
        ("Whataburger", "https://whataburger.com/"), ("Raising Cane's", "https://www.raisingcanes.com/"),
        ("Outback Steakhouse", "https://www.outback.com/"), ("Red Lobster", "https://www.redlobster.com/"),
    ],
    "Internet and technology": [
        ("1Password", "https://1password.com/"), ("Proton", "https://proton.me/"),
        ("Intuit QuickBooks", ""),  # same domain/support operation as TurboTax: excluded below
    ],
    "Streaming and entertainment": [
        ("SoundCloud", "https://soundcloud.com/"), ("Scribd", "https://www.scribd.com/"),
    ],
    "Home improvement": [
        ("Pella", "https://www.pella.com/"), ("Tempur-Pedic", "https://www.tempurpedic.com/"),
        ("Purple", "https://purple.com/"), ("Carrier", "https://www.carrier.com/"),
    ],
    "Consumer electronics": [
        ("Panasonic", "https://na.panasonic.com/"), ("Philips", "https://www.usa.philips.com/"),
    ],
    "Hotels and hospitality": [
        ("Holland America Line", "https://www.hollandamerica.com/"),
    ],
    "Utilities": [
        ("Spire Energy", "https://www.spireenergy.com/"),
    ],
}

TARGET_SIZE = 500


def domain_of(url: str) -> str:
    """Registrable-ish domain (last two labels; aldi.us stays aldi.us). Matches crawler.brands.domain_of."""
    from urllib.parse import urlsplit
    host = urlsplit(url).netloc.lower().split(":")[0]
    return ".".join(host.split(".")[-2:])


def brand_key(name: str) -> str:
    s = name.lower().replace("&", " and ").replace("+", " plus ")
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")


def _build() -> list[dict]:
    groups: dict[str, list[tuple[str, str]]] = {g: [] for g in INDUSTRY_GROUPS}
    for src in (_RAW, _EXTRA):
        for g, items in src.items():
            groups[g].extend((n, u) for n, u in items if u)  # entries without a URL are documented exclusions
    # Round-robin interleave so batches mix industries; Phase 1 brands come first in their groups.
    order: list[tuple[str, str, str]] = []
    idx = 0
    while any(idx < len(v) for v in groups.values()):
        for g in INDUSTRY_GROUPS:
            if idx < len(groups[g]):
                order.append((groups[g][idx][0], g, groups[g][idx][1]))
        idx += 1
    out = []
    for rank, (name, group, url) in enumerate(order, start=1):
        out.append({"rank": rank, "key": brand_key(name), "name": name, "industry_group": group,
                    "website": url, "homepage_url": url, "domain": domain_of(url),
                    "phase": 1 if name in PHASE1_GROUP else 2})
    return out


_ALL = _build()
MASTER_BRANDS: list[dict] = _ALL[:TARGET_SIZE]
# Candidates beyond 500 (lowest round-robin positions): a reserve used only to replace an entry
# whose official website proves invalid. They are not part of the master list.
RESERVE_BRANDS: list[dict] = _ALL[TARGET_SIZE:]
