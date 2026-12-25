"""Interactive single-car installer. No model requests before explicit confirmation."""
from http.client import HTTPException
from pathlib import Path
import os
import sys

import car_catalog


def locations(root):
    paths = [root / 'Saved', root / 'Builds' / 'Shipping' / 'Windows' / 'ApexEarth' / 'Saved',
             root / 'Builds' / 'Development' / 'Windows' / 'ApexEarth' / 'Saved']
    if os.environ.get('LOCALAPPDATA'):
        paths.insert(0, Path(os.environ['LOCALAPPDATA']) / 'ApexEarth' / 'Saved')
    # Only an already launched game can tell us which directory is active.
    return [p / 'CarPacks' for p in paths if (p / 'CarPacks').is_dir()]


def main():
    root = Path(__file__).resolve().parents[1]
    cars = car_catalog.catalog()
    print(f'APEX EARTH  /  {len(cars)} optional fictional CC0 cars  /  Kayque Rotondo')
    print('The source models are low-poly. Cockpit and wheel geometry use a base car.')
    while True:
        query = input('Search (e.g. AWD, hatchback, 1993), blank for all or Q to leave: ').strip().casefold()
        if query == 'q':
            return
        choices = [car for car in cars.values() if all(t in car.summary().casefold() for t in query.split())]
        for i, car in enumerate(choices,1):
            print(f'{i:2}   {car.summary()}')
        if not choices:
            print('No matches.')
            continue
        selected = input('Choose one number or press Enter to search again: ').strip()
        if selected.isdecimal() and 1 <= int(selected) <= len(choices):
            car = choices[int(selected)-1]
            break
    folders = locations(root)
    for i, folder in enumerate(folders,1):
        print(f'{i}. {folder}')
    if not folders:
        print('No game folder found. Launch the game once or choose its existing Saved/CarPacks directory.')
    text = input('Choose a folder number or paste an existing CarPacks path: ').strip().strip('"')
    if text.isdecimal() and 1 <= int(text) <= len(folders):
        folder = folders[int(text)-1]
    else:
        folder = Path(text).expanduser()
    if not folder.is_absolute() or not folder.is_dir() or folder.name.casefold() != 'carpacks':
        raise SystemExit('Expected the full path to an existing CarPacks folder. Nothing downloaded.')
    print(f'Car: {car.summary()}\nSource: {car.url}\nGame folder: {folder}')
    args = ['fetch', car.id, '--out', str(root / 'Saved' / 'CarSources'), '--install', str(folder)]
    if car.id == 'rally_hatchback_turquesa':
        print(f'This car has no usable physics sheet. All driving settings will come from {car.base}.')
        args.append('--no-spec')
        prompt = 'Download the body from GitHub and install with inherited settings? [y/N] '
    else:
        prompt = 'Download this car and its specification from GitHub and install? [y/N] '
    if input(prompt).strip().casefold() != 'y':
        return
    return car_catalog.main(args)


if __name__ == '__main__':
    if sys.version_info < (3, 11):
        raise SystemExit('Use Python 3.11 or newer.')
    try:
        sys.exit(main())
    except (OSError, ValueError, EOFError, KeyboardInterrupt, HTTPException) as exc:
        raise SystemExit(f'Installation stopped: {exc}') from None
