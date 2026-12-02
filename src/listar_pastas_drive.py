from drive_auth import criar_drive_service

def main():
    print("Conectando ao Google Drive...")
    drive = criar_drive_service()

    print("\nPastas visíveis para esta conta:\n")

    page_token = None
    total = 0

    while True:
        resposta = drive.files().list(
            q="mimeType='application/vnd.google-apps.folder' and trashed=false",
            spaces="drive",
            fields="nextPageToken, files(id,name)",
            pageSize=1000,
            pageToken=page_token,
            supportsAllDrives=True,
            includeItemsFromAllDrives=True,
        ).execute()

        pastas = resposta.get("files", [])

        for pasta in pastas:
            total += 1
            print(f"{total:04d} | {pasta.get('name')} | {pasta.get('id')}")

        page_token = resposta.get("nextPageToken")
        if not page_token:
            break

    print("\n" + "=" * 72)
    print(f"TOTAL DE PASTAS VISÍVEIS: {total}")
    print("=" * 72)

    if total == 0:
        print(
            "\nNenhuma pasta foi encontrada. "
            "Verifique se o OAuth foi autorizado na conta Google correta."
        )

if __name__ == "__main__":
    main()