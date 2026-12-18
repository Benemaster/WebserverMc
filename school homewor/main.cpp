/*
 * Autor:   Benedict Gropp
 * Datum:   13.11.2026
 * File:    Postleizahlen sortieren
 */

#include <iostream>
#include <string>

using namespace std;

struct PostleizahlenDatensatz
{
    int Postleizahl;
    string Ortsname;
};

PostleizahlenDatensatz adressen[] = {
    {21337, "Lüneburg"},
    {29588, "Oetzen"},
    {29525, "Uelzen"},
    {21335, "Lüneburg"},
    {21339, "Lüneburg"},
    {24768, "Rendsburg"},
    {22359, "Hamburg"},
    {23556, "Lübeck"}};
const int n = sizeof(adressen) / sizeof(adressen[0]);

void druckeListe(const PostleizahlenDatensatz liste[], int n);
void tausche(PostleizahlenDatensatz &a, PostleizahlenDatensatz &b);
void sortiere(PostleizahlenDatensatz liste[], int n, bool nachOrtsname);

int main()
{
    cout << "Urspruengliche Reihenfolge:" << endl;
    druckeListe(adressen, n);

    sortiere(adressen, n, false);
    cout << endl
         << "Nach Postleitzahl sortiert:" << endl;
    druckeListe(adressen, n);

    sortiere(adressen, n, true);
    cout << endl
         << "Nach Ortsname sortiert:" << endl;
    druckeListe(adressen, n);

    return 0;
}

void druckeListe(const PostleizahlenDatensatz liste[], int n)
{
    for (int i = 0; i < n; i++)
    {
        cout << liste[i].Postleizahl << " - " << liste[i].Ortsname << endl;
    }
}

void tausche(PostleizahlenDatensatz &a, PostleizahlenDatensatz &b)
{
    PostleizahlenDatensatz temp = a;
    a = b;
    b = temp;
}

void sortiere(PostleizahlenDatensatz liste[], int n, bool nachOrtsname)
{
    for (int i = 0; i < n - 1; i++)
    {
        for (int k = i + 1; k < n; k++)
        {
            bool vertauschen = nachOrtsname
                                   ? liste[i].Ortsname > liste[k].Ortsname
                                   : liste[i].Postleizahl > liste[k].Postleizahl;
            if (vertauschen)
                tausche(liste[i], liste[k]);
        }
    }
}

void binaerSuche(const PostleizahlenDatensatz liste[], int n, int plz)
{
    int links = 0;
    int rechts = n - 1;
    while (links <= rechts)
    {
        int mitte = links + (rechts - links) / 2;
        if (liste[mitte].Postleizahl == plz)
        {
            cout << "Gefunden: " << liste[mitte].Postleizahl << " - " << liste[mitte].Ortsname << endl;
            return;
        }
        else if (liste[mitte].Postleizahl < plz)
        {
            links = mitte + 1;
        }
        else
        {
            rechts = mitte - 1;
        }
    }
    cout << "Postleitzahl " << plz << " nicht gefunden." << endl;
}