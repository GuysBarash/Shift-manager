# מנהל משמרות

אפליקציית שיבוץ משמרות ויציאות בעברית (Next.js + Supabase, פריסה ב-Vercel).

## כלל ברזל: שום פרט אמיתי ב-git

ה-repo ציבורי. שמות, טלפונים, מקומות, סמלים, תאריכי עונה, כתובות המערכת ומזהי גיליונות נשמרים רק ב-`private/` (לא ב-git, לא מועלה ל-Vercel).
כל הנתונים ב-repo בדיוניים. לפני כל commit: `git diff --cached`.

## מה יש כאן

| תיקייה | תוכן |
|---|---|
| `src/` | האפליקציה |
| `supabase/migrations/` | מבנה מסד הנתונים, לפי הסדר. הסבר: `supabase/SCHEMA.md` |
| `supabase/seed.sql` | נתוני דוגמה בדיוניים |
| `examples/` | גיליון סד"כ לדוגמה |
| `scripts/db-backup.mjs` | גיבוי ושחזור מקומי |
| `scripts/simulate-shifts.ts` | הרצת אלגוריתם השיבוץ בלי מסד נתונים |
| `roster/` | כלי Python לבניית לוח יציאות (`roster/README.md`) |
| `docs/` | פריסה (`DEPLOY.md`), אלגוריתם השיבוץ (`shift-algorithm.md`) |

## דוגמה מקומית (Docker)

```bash
npm install
```
```bash
npx supabase start
```

צור `.env.development.local` עם `NEXT_PUBLIC_SUPABASE_URL=http://127.0.0.1:54321` ועם `NEXT_PUBLIC_SUPABASE_ANON_KEY` (ה-publishable key שהפקודה הדפיסה). הקובץ גובר על `.env.local`.

```bash
npm run dev
```

כניסה: שם מתוך `supabase/seed.sql`. מנהל לדוגמה: `מנחם בגין`.

## הקמה לעונה חדשה

1. **Supabase.** אפשר לשחזר פרויקט מושהה מה-Dashboard (עד שנה מההשהיה), או לפתוח פרויקט חדש:
   ```bash
   npx supabase login
   ```
   ```bash
   npx supabase link --project-ref <ref>
   ```
   ```bash
   npx supabase db push
   ```
2. **משתני סביבה** ב-`.env.local` וב-Vercel (רשימה: `.env.local.example`).
3. **אנשים.** אפשר להיכנס רק בשם שקיים בטבלה, ואין באפליקציה מסך להוספת אנשים. מוסיפים ב-SQL Editor:
   ```sql
   insert into public.profiles (id, full_name, sambatz, is_admin, role)
   values (gen_random_uuid(), 'שם מלא', true, false, 'מבצעים');
   ```
   - השם המלא הוא גם סיסמת הכניסה.
   - `sambatz` = משתבץ למשמרות. `is_admin` = רשאי לשנות תפקידים ולראות את לשונית "גישה".
   - תפקידים מוכרים: `src/lib/roster.ts` (`ROLE_GROUPS`).
   - להבאת אנשי העונה הקודמת, ראה "גיבוי ושחזור".
4. **תאריכים.** `src/lib/schedule-range.ts` (יום אחרון) ו-`src/lib/holidays.ts` (חגים).
5. **גיליון הסד"כ.** מבנה כמו `examples/roster-passover-filled.xlsx`:
   - לשונית בשם `מכלול כללי חדש` בדיוק.
   - שורה 2: התווית `תאריך`, ואחריה תאריך בכל עמודה.
   - משורה 6: אדם בכל שורה; תפקיד מימין לשם, והשם זהה לשם שבטבלה.
   - `V` = בבסיס. כל דבר אחר = בבית.
6. **משיכה מ-Drive.** להגדיר `ROSTER_SHEET_ID`. לשתף את הגיליון רק עם חשבון שירות (הוראות בסוף `src/lib/roster-fetch.ts`), לא עם "כל מי שיש לו קישור".
7. **פריסה.** `docs/DEPLOY.md`.

## תפעול שוטף

- **חופש:** מעלים את קובץ הגאנט או לוחצים "משיכה מ-Drive". הייבוא מחליף את כל החופשים של כל מי שמופיע בקובץ.
- **משמרות:** "מצב עריכה", בוחרים אדם וצובעים, ואז "שמור". "השלם מכאן" משבץ אוטומטית ושומר על שיבוצים ידניים. "מחק מכאן" מוחק קדימה.
- **היסטוריה:** ביטול שינויים במשמרות.
- **אנשים:** מנהל מסמן מי משתבץ.
- **גישה** (מנהל, עם `ACCESS_LOG_KEY`): מתי כל אחד נכנס לאחרונה.
- **משימה יומית** (`vercel.json`): מושכת את גיליון הסד"כ פעם ביום. דורשת `CRON_SECRET`.

## גיבוי ושחזור

קורא את `.env.local` (כולל `SUPABASE_SERVICE_ROLE_KEY`). הפלט מכיל שמות אמיתיים ונשאר ב-`private/`.

```bash
node scripts/db-backup.mjs export
```

שחזור, רק לתוך מסד ריק שהוחלו עליו המיגרציות (בלי seed):

```bash
node scripts/db-backup.mjs restore private/backup-YYYY-MM-DD
```

## סיום עונה

1. `export`, ולוודא שמספרי השורות סבירים.
2. להסיר את `crons` מ-`vercel.json` ולפרוס.
3. לבטל את שיתוף הגיליון.
4. להשהות את פרויקט Supabase (או למחוק אותו, אחרי בדיקת השחזור).

## הרצת אלגוריתם השיבוץ על הדוגמה

```bash
node scripts/simulate-shifts.ts
```
