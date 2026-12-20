# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

Primary, confirmed 2026-12-15: the elderly patient, at home in Taiwan, who takes several medicines at fixed times and wants to know "what do I take now, and have I taken it?". Reads Traditional Chinese first (English is the second language of the app).

Confirmed in the second interview (2026-12-15): aged 65-75, uses LINE every day on their own phone, can tap and scroll. The three hardest things are seeing small text, tapping exactly, and remembering whether a medicine was already taken.

Secondary: family members and caregivers, who check the record, confirm uncertain doses, manage contacts and set up the robot. Their tools stay available but come after the patient's own task.

## Product Purpose

Reminds the patient at medicine time, watches the dose being taken through a camera or the companion robot (小慈), keeps the day's record, and tells the family when something needs a person. Success: the patient sees the next dose and its state at once, and no dose is taken twice or forgotten.

## Positioning

The record comes from a dose that was watched, not only from a tapped button. When the system is not sure it says so and asks a person; it never claims the pill itself was verified.

## Operating Context

- The patient's own phone comes first. Also: laptop browser, and an embedded browser on the Kebbi robot (Chrome 88 level: no modern-only CSS without a fallback).
- Doses have the states due, later today, awaiting confirmation, taken, skipped, missed. Overdose protection can block a dose and says why.
- Pages: today, medicines, scan a prescription, history, conversations with 小慈, emotion, family, settings, camera intake, sign-in by face, registration, onboarding, legal notices.

## Capabilities and Constraints

- React, Tailwind 4, i18next; every text lives in `src/i18n.ts` in both languages. No text is added in one language only.
- The camera recognises hand-to-mouth movement only. It cannot see which pill, how many, or that it was swallowed. No screen may imply more.
- Expression readings are an estimate, never a diagnosis; their disclaimer stays on screen.
- All existing functions, routes and safety wording survive a redesign.

## Brand Commitments

Product name MedAiCarePlus; HealSmart mark (`public/healsmart-mark.png`); the robot is called 小慈. No colour or typeface is binding.

Confirmed: serious and trustworthy, like a good clinic where a nurse explains clearly. Rejected by the user: too much on one screen, and harsh colours (black, bright yellow, strong red, dark blue).

## Product Principles

1. The current dose comes before everything else: the first page shows only the next medicine, then the menu.
2. Every other page (chat history, record, family, settings and the rest) is reached by a big, clear, labelled button.
3. A medicine is recognised by its name in large text and the amount to take.
4. The page always says plainly whether a medicine was already taken.
5. One plain sentence beats a chart; charts stay simple (ticks and crosses, labelled bars, faces).
6. State is said in words and a shape, never by colour alone.
7. When unsure, ask a person and say so.

## Accessibility & Inclusion

Made for older eyes and hands: very large text, high contrast (at least WCAG AA, aim for AAA on body text), touch targets of 56 px or more for main actions, icons always with a written label, reduced motion respected.
