from source.llm import extract_toc_page  


ocr_p1 = "In This Issue:\n\nINTERNATIONAL LEGAL MECHANISMS TO ACHIEVE ENVIRONMENTAL\nJUSTICE AND ECOSYSTEM BALANCE IN THE GLOBAL SOUTH\n\n2 | Eprrors Note\nby Rebecca Yant and Max Kobernick\n\n4 | BEYOND BorDERS: SOCIOENVIRONMENTAL DISASTERS AND TRANSNATIONAL LITIGATION\nby Helena C. Refosco and Lutiana Valadares\n\n17. | Tue Biccest Carcu: How THE UNFCCC Loss AND DAMAGE MECHANISM AND\nIUU Data SHARING CAN Support PACIFIC ISLANDS AND THEIR TUNA\nby Chloe Wallace (Nguyen)\n\nhttps://www.american.edu/wel/impact/initiatives-programs/environment/\n\n"

img_path1 = "/Users/anutej/Code/Git/Integrated-Hein/LLM/0001.png"

ocr_p2 = "BORROWED ROBES: COMPARATIVE INSIGHTS\nON SUA SPONTE AUTHORITY AND AFFIRMATIVE\nDEFENSES\n\nCesare Cavallini*\n\nAbstract\n\nAffirmative defenses are usually the responsibility of litigants; however, U.S. courts increasingly address them sua sponte under the “Gorilla Rule,” stepping in when issues are so obvious that they are overlooked. If unchecked, such interventions risk turning judges into de facto lawmakers, moving away from their neutral role, while appellate guidance offers mixed signals that can leave lower courts uncertain. Lessons from continental civil-law systems, where proactive judicial involvement is common but carefully limited, show a clear way forward: courts can fill procedural and substantive gaps decisively without overstepping their bounds. This approach corrects procedural stagnation and safeguards party autonomy. This Article argues that adopting structured sua sponte authority in some cases can be crucial for raising affirmative defenses, rather than merely optional. When properly calibrated, judicial initiative transforms perceived overreach into a principled tool, enabling courts to address essential issues parties fail to raise, uphold fairness, and deliver justice efficiently—all while respecting the adversarial process and constitutional limits.\n\nCONTENTS\n\nINTRODUCTION ............................................................................. 220\nI. SUA SPONTE JUDICIAL POWER IN THE U.S. (APPELLATE) COURTS: THE INTRICATE LANDSCAPE ..................................................... 224\nA. WAIVER, FORFEITURE, AND PLAIN ERROR. PREMISE ON THE JUDICIAL INITIATIVE IN AFFIRMATIVE DEFENSES. ..................... 224\nB. THE “GORILLA RULE” AND THE UNQUESTIONED SUA SPONTE RELIEF FROM JURISDICTIONAL ISSUES. ........................................ 226\nC. STATUTE OF LIMITATIONS AND QUALIFIED IMMUNITY ............. 228\nD. RES JUDICATA AND ISSUE PRECLUSION ..................................... 236\nII. FINDING THE SUA SPONTE POWER GUIDELINES ....................... 237\nA. THE COURTS’ TOO-DISCRETIONARY POWERS IN ACTING SUA SPONTE: WHAT ABOUT AFFIRMATIVE DEFENSES? ..................... 238\nB. RAISING OR DECIDING ISSUES SUA SPONTE BY COURTS? ...... 242\n\n219"

img_path2 = "/Users/anutej/Code/Git/Integrated-Hein/LLM/0219.png"


def Is_This_TOC_HARD_Check():


    print("Scanning SDLP Page: Need to Return YES") 
    llm_result = extract_toc_page(ocr_p1, image_path=img_path1)    
    print(f'SDLP Response: {llm_result}')



    print("Scanning SDLP Page: Need to Return YES") 
    llm_result = extract_toc_page(ocr_p2, image_path=img_path2)    
    print(f'SDLP Response: {llm_result}')

