import { useEffect, useId, useRef, useState } from "react";
import { Loader2, MapPin, Search, X } from "lucide-react";
import { useDebounce } from "../hooks/useDebounce";
import { geocodeLocations } from "../services/api";

export function LocationAutocomplete({
  id,
  label,
  placeholder,
  value,
  onSelect,
  error,
  disabled = false,
}) {
  const [inputText, setInputText] = useState(value?.formatted_address || "");
  const [suggestions, setSuggestions] = useState([]);
  const [isOpen, setIsOpen] = useState(false);
  const [isSearching, setIsSearching] = useState(false);
  const [searchError, setSearchError] = useState(null);
  const [hasSearched, setHasSearched] = useState(false);
  const [activeIndex, setActiveIndex] = useState(-1);

  const listboxId = useId();
  const containerRef = useRef(null);
  const skipNextFetchRef = useRef(false);
  const debouncedQuery = useDebounce(inputText, 350);

  useEffect(() => {
    const nextText = value?.formatted_address || "";
    if (nextText !== inputText && value) {
      skipNextFetchRef.current = true;
      setInputText(nextText);
      setIsOpen(false);
    }
  }, [value]);

  useEffect(() => {
    const handleOutsideClick = (e) => {
      if (containerRef.current && !containerRef.current.contains(e.target)) {
        setIsOpen(false);
      }
    };
    document.addEventListener("mousedown", handleOutsideClick);
    return () => document.removeEventListener("mousedown", handleOutsideClick);
  }, []);

  useEffect(() => {
    const trimmed = debouncedQuery.trim();
    if (skipNextFetchRef.current) {
      skipNextFetchRef.current = false;
      return;
    }
    if (value && trimmed === value.formatted_address) {
      return;
    }
    if (trimmed.length < 2) {
      setSuggestions([]);
      setIsSearching(false);
      setSearchError(null);
      setHasSearched(false);
      return;
    }

    const controller = new AbortController();
    setIsSearching(true);
    setSearchError(null);

    geocodeLocations(trimmed, { signal: controller.signal })
      .then((data) => {
        setSuggestions(Array.isArray(data.results) ? data.results : []);
        setHasSearched(true);
        setIsOpen(true);
        setActiveIndex(-1);
      })
      .catch((err) => {
        if (err.name === "AbortError") return;
        setSuggestions([]);
        setSearchError(err.message || "Location search failed.");
        setHasSearched(true);
        setIsOpen(true);
      })
      .finally(() => {
        setIsSearching(false);
      });

    return () => controller.abort();
  }, [debouncedQuery, value]);

  const handleInputChange = (e) => {
    const next = e.target.value;
    setInputText(next);
    setSearchError(null);
    if (value) {
      onSelect(null);
    }
    if (next.trim().length >= 2) {
      setIsOpen(true);
    } else {
      setIsOpen(false);
      setSuggestions([]);
      setHasSearched(false);
    }
  };

  const handlePickSuggestion = (loc) => {
    skipNextFetchRef.current = true;
    setInputText(loc.formatted_address);
    setSuggestions([]);
    setIsOpen(false);
    setHasSearched(false);
    setSearchError(null);
    setActiveIndex(-1);
    onSelect(loc);
  };

  const handleClear = () => {
    skipNextFetchRef.current = false;
    setInputText("");
    setSuggestions([]);
    setIsOpen(false);
    setHasSearched(false);
    setSearchError(null);
    setActiveIndex(-1);
    onSelect(null);
  };

  const handleKeyDown = (e) => {
    if (!isOpen || suggestions.length === 0) {
      if (e.key === "Escape") {
        setIsOpen(false);
      }
      return;
    }

    if (e.key === "ArrowDown") {
      e.preventDefault();
      setActiveIndex((prev) => (prev + 1) % suggestions.length);
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setActiveIndex((prev) => (prev <= 0 ? suggestions.length - 1 : prev - 1));
    } else if (e.key === "Enter" && activeIndex >= 0) {
      e.preventDefault();
      handlePickSuggestion(suggestions[activeIndex]);
    } else if (e.key === "Escape") {
      e.preventDefault();
      setIsOpen(false);
    }
  };

  const activeDescendantId =
    activeIndex >= 0 && suggestions[activeIndex]
      ? `${listboxId}-option-${activeIndex}`
      : undefined;

  return (
    <div ref={containerRef} className="relative">
      <label
        htmlFor={id}
        className="mb-1 block text-xs font-semibold text-slate-700"
      >
        {label}
      </label>
      <div className="relative">
        <Search
          className="pointer-events-none absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2 text-slate-400"
          aria-hidden="true"
        />
        <input
          id={id}
          type="text"
          value={inputText}
          onChange={handleInputChange}
          onKeyDown={handleKeyDown}
          onFocus={() => {
            if (suggestions.length > 0 || searchError || hasSearched) {
              setIsOpen(true);
            }
          }}
          placeholder={placeholder}
          disabled={disabled}
          autoComplete="off"
          role="combobox"
          aria-autocomplete="list"
          aria-expanded={isOpen}
          aria-controls={listboxId}
          aria-activedescendant={activeDescendantId}
          aria-invalid={Boolean(error)}
          className={`w-full rounded-md border bg-white py-1.5 pr-8 pl-8 text-sm text-slate-900 placeholder:text-slate-400 disabled:bg-slate-100 ${
            error
              ? "border-red-500 focus:border-red-600"
              : "border-slate-300 focus:border-[#1e3a8a]"
          }`}
        />
        {isSearching ? (
          <Loader2
            className="absolute top-1/2 right-2.5 h-3.5 w-3.5 -translate-y-1/2 animate-spin text-slate-500"
            aria-label="Searching locations"
          />
        ) : inputText ? (
          <button
            type="button"
            onClick={handleClear}
            disabled={disabled}
            aria-label={`Clear ${label}`}
            className="absolute top-1/2 right-2 -translate-y-1/2 rounded p-0.5 text-slate-400 hover:text-slate-700"
          >
            <X className="h-3.5 w-3.5" aria-hidden="true" />
          </button>
        ) : null}
      </div>

      {value ? (
        <p className="mt-1 flex items-center gap-1 text-[11px] text-emerald-700">
          <MapPin className="h-3 w-3 shrink-0" aria-hidden="true" />
          <span>
            Verified coordinates: {value.latitude.toFixed(4)}, {value.longitude.toFixed(4)}
          </span>
        </p>
      ) : null}

      {error ? (
        <p className="mt-1 text-xs text-red-700" role="alert">
          {error}
        </p>
      ) : null}

      {isOpen ? (
        <div
          id={listboxId}
          role="listbox"
          aria-label={`${label} suggestions`}
          className="absolute z-30 mt-1 max-h-56 w-full overflow-y-auto rounded-md border border-slate-300 bg-white shadow-lg"
        >
          {isSearching ? (
            <div className="px-3 py-2 text-xs text-slate-500">
              Searching addresses...
            </div>
          ) : searchError ? (
            <div className="px-3 py-2 text-xs text-red-700" role="alert">
              {searchError}
            </div>
          ) : suggestions.length === 0 && hasSearched ? (
            <div className="px-3 py-2 text-xs text-slate-600">
              No matching locations found. Try a city, state, or full address.
            </div>
          ) : (
            suggestions.map((loc, index) => {
              const isHighlighted = index === activeIndex;
              return (
                <button
                  key={`${loc.formatted_address}-${loc.latitude}-${loc.longitude}-${index}`}
                  id={`${listboxId}-option-${index}`}
                  type="button"
                  role="option"
                  aria-selected={isHighlighted}
                  onClick={() => handlePickSuggestion(loc)}
                  className={`flex w-full items-start gap-2 border-b border-slate-100 px-3 py-2 text-left text-xs last:border-b-0 ${
                    isHighlighted ? "bg-slate-100 text-slate-950" : "hover:bg-slate-50"
                  }`}
                >
                  <MapPin
                    className="mt-0.5 h-3.5 w-3.5 shrink-0 text-slate-500"
                    aria-hidden="true"
                  />
                  <div>
                    <div className="font-medium text-slate-900">
                      {loc.formatted_address}
                    </div>
                    <div className="text-[11px] text-slate-500">
                      {[loc.region, loc.country].filter(Boolean).join(", ")} (
                      {loc.latitude.toFixed(3)}, {loc.longitude.toFixed(3)})
                    </div>
                  </div>
                </button>
              );
            })
          )}
        </div>
      ) : null}
    </div>
  );
}
