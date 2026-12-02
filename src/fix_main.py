with open('main.py', 'r', encoding='utf-8') as f:
    content = f.read()

# Add override after research as well (in case research overwrites it)
old = '''        research.pesquisar(
            dossie=dossie,
            logger=logger,
        )

        dossie.salvar_json()

        validator.validar('''

new = '''        research.pesquisar(
            dossie=dossie,
            logger=logger,
        )

        # === RE-APLY OVERRIDE APOS PESQUISA (caso research sobrescreva) ===
        process_name = dossie.obter("processamento.nome", "")
        if process_name:
            parts = process_name.rsplit("-", 2)
            if len(parts) >= 3:
                drive_folder_id = parts[0]
            else:
                drive_folder_id = process_name
        else:
            drive_folder_id = ""

        override_cats = {
            "1ULr7fZ5JGPQfE1Zyyqis70nXAahRGzKs": "MLB194430",
            "1XQlO0jWOot-o1ieDPl_bCQIDcf94WJex": "MLB193933",
            "1SyVOHx_71_Z0U8UDjPIPZOKAod92pAqv": "MLB433652",
            "1LX4Oystn9Z6K9IOnFsMex9B01hC0MhN7": "MLB115601",
            "1dOJBuEYQiHE4o9hPhLhRM04BAeQo7HWW": "MLB433652",
            "1cZefSHDg8xDO8Y4pKSCBkxIdUvimNUlT": "MLB194772",
            "1wu_yF663r7SdtvmDpOjyVrM-9GWuydGT": "MLB194431",
            "1jHhZ2cJailJ6Bn9w-SoSyGSOH7lLjz62": "MLB431318",
            "1c1NOZbFoS0yLVED-rqHzs-Nr-4U9YMgh": "MLB428983",
            "1D5w5Uww0P3udEG1po13QRcKLZwL5sULj": "MLB456284",
            "1KqTBbH_U9zYvgznE3mk58imuBuxufeuS": "MLB194430",
        }

        drive_folder_id_upper = drive_folder_id.upper()
        cat_id = None
        for key, value in override_cats.items():
            if key.upper() == drive_folder_id_upper:
                cat_id = value
                break

        if cat_id:
            dossie.definir("mercado_livre.category_id", cat_id)
            dossie.definir("mercado_livre.categoria_sugerida", "Fechadura de Capos" if drive_folder_id_upper == "1ULR7FZ5JGPQFE1ZYYQIS70NXAAHRGZKS" else "Tubos de Entrada de Ar" if drive_folder_id_upper == "1XQLO0JWOOT-O1IEDPL_BCQIDCF94WJEX" else "Outros - Sistema Eletrico" if drive_folder_id_upper in ("1SYVOHX_71_Z0U8UDJPIPZOKAOD92PAQV", "1DOJBUEYQIHE4O9HPHLHRM04BAEQO7HWW") else "De Espelhos Laterais" if drive_folder_id_upper == "1LX4OYSTN9Z6K9IONFSMEX9B01HC0MHN7" else "Abertura Tanque de Combustivel" if drive_folder_id_upper == "1CZEFSHDG8XDO8Y4PKSCBKXIDUVIMNULT" else "Fechaduras de Portas" if drive_folder_id_upper == "1WU_YF663R7SDTVMDPOJYVRM-9GWUYDGT" else "Modulos de Fusiveis" if drive_folder_id_upper == "1JHHZ2CJAILJ6BN9W-SOSYGSOH7LLJZ62" else "Maconetas para Portas" if drive_folder_id_upper == "1C1NOZBFOS0YLVED-RQHZS-NR-4U9YMGH" else "Bombas de Combustivel" if drive_folder_id_upper == "1D5W5UWW0P3UDEG1PO13QRCKLZWL5SULJ" else "Fechadura de Capos")
            dossie.definir("mercado_livre.categoria_validada", True)
            logger.escrever(f"OVERRIDE (pos-pesquisa): Categoria forcada para {cat_id} na pasta {drive_folder_id}")

        dossie.salvar_json()

        validator.validar('''

if old in content:
    content = content.replace(old, new)
    with open('main.py', 'w', encoding='utf-8') as f:
        f.write(content)
    print('SUCCESS: Added override after research!')
else:
    print('NOT FOUND')